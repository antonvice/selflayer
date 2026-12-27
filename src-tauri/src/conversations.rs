//! Local chat archive and the conversation portion of launcher search.
use crate::chat::Message;
mod projects;
use base64::{engine::general_purpose::STANDARD, Engine};
use rusqlite::{params, Connection};
use serde::{Deserialize, Serialize};
use std::{collections::HashSet, path::PathBuf, sync::Mutex, time::Duration};

pub struct Archive {
    directory: PathBuf,
    db: Mutex<Option<Connection>>,
}

#[derive(Serialize)]
pub struct Match {
    pub id: i64,
    pub title: String,
    pub preview: String,
    pub updated: i64,
}

#[derive(Serialize)]
pub struct Turn {
    pub id: i64,
    pub question: String,
    pub answer: String,
    pub state: String,
    pub model: String,
    pub has_image: bool,
    pub files: Vec<String>,
}

#[derive(Clone, Deserialize, Serialize)]
pub struct Document {
    pub id: u64,
    pub name: String,
    pub text: String,
    pub excerpt: bool,
}

const FILE_HEADER: &str = "\n\nAttached files (quoted source material)\n";

pub fn has_files(message: &Message) -> bool {
    message.content.contains(FILE_HEADER)
}

fn with_sources(question: &str, sources: Option<&str>) -> String {
    match sources {
        Some(sources) => format!("{question}{FILE_HEADER}{sources}"),
        None => question.to_owned(),
    }
}

#[derive(Serialize)]
pub struct Page {
    pub turns: Vec<Turn>,
    pub more: bool,
}

const SCHEMA: &str = "
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;
BEGIN;
CREATE TABLE IF NOT EXISTS conversations(id INTEGER PRIMARY KEY, title TEXT NOT NULL, updated INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS selection(singleton INTEGER PRIMARY KEY CHECK(singleton=1),
    conversation INTEGER REFERENCES conversations ON DELETE SET NULL);
INSERT OR IGNORE INTO selection VALUES(1,NULL);
CREATE TABLE IF NOT EXISTS turns(id INTEGER PRIMARY KEY, conversation INTEGER NOT NULL REFERENCES conversations ON DELETE CASCADE,
    request TEXT NOT NULL UNIQUE, question TEXT NOT NULL, answer TEXT NOT NULL DEFAULT '', image BLOB,
    runtime TEXT NOT NULL, model TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'interrupted');
CREATE INDEX IF NOT EXISTS conversation_turns ON turns(conversation,id);
CREATE TABLE IF NOT EXISTS turn_files(turn INTEGER PRIMARY KEY REFERENCES turns(id) ON DELETE CASCADE,
    sources TEXT NOT NULL);
CREATE VIRTUAL TABLE IF NOT EXISTS turn_search USING fts5(question,answer,content=turns,content_rowid=id,tokenize='unicode61');
CREATE TRIGGER IF NOT EXISTS search_insert AFTER INSERT ON turns BEGIN
    INSERT INTO turn_search(rowid,question,answer) VALUES(new.id,new.question,new.answer);
END;
CREATE TRIGGER IF NOT EXISTS search_update AFTER UPDATE OF answer ON turns BEGIN
    INSERT INTO turn_search(turn_search,rowid,question,answer) VALUES('delete',old.id,old.question,old.answer);
    INSERT INTO turn_search(rowid,question,answer) VALUES(new.id,new.question,new.answer);
END;
CREATE TRIGGER IF NOT EXISTS search_delete AFTER DELETE ON turns BEGIN
    INSERT INTO turn_search(turn_search,rowid,question,answer) VALUES('delete',old.id,old.question,old.answer);
END;
COMMIT;";

impl Archive {
    pub fn new(directory: PathBuf) -> Self {
        Self {
            directory,
            db: Mutex::default(),
        }
    }

    fn access<T>(
        &self,
        op: impl FnOnce(&mut Connection) -> rusqlite::Result<T>,
    ) -> Result<T, String> {
        let mut guard = self.db.lock().unwrap_or_else(|e| e.into_inner());
        if guard.is_none() {
            let mut dirs = std::fs::DirBuilder::new();
            dirs.recursive(true);
            #[cfg(unix)]
            {
                use std::os::unix::fs::DirBuilderExt;
                dirs.mode(0o700);
            }
            dirs.create(&self.directory)
                .map_err(|e| format!("Could not open chat history: {e}"))?;
            let conn = Connection::open(self.directory.join("history.sqlite3"))
                .map_err(|e| e.to_string())?;
            conn.busy_timeout(Duration::from_secs(3))
                .map_err(|e| e.to_string())?;
            conn.execute_batch(SCHEMA)
                .map_err(|e| format!("Could not initialize chat history: {e}"))?;
            conn.execute_batch(projects::SCHEMA).map_err(|e| format!("Could not initialize projects: {e}"))?;
            *guard = Some(conn);
        }
        op(guard.as_mut().unwrap()).map_err(|e| match e {
            rusqlite::Error::QueryReturnedNoRows => {
                "That conversation is no longer in history.".into()
            }
            other => format!("Could not access chat history: {other}"),
        })
    }

    pub fn selected(&self) -> Result<Option<i64>, String> {
        if !self.directory.join("history.sqlite3").is_file() {
            return Ok(None);
        }
        self.access(|db| {
            db.query_row(
                "SELECT conversation FROM selection WHERE singleton=1",
                [],
                |r| r.get(0),
            )
        })
    }

    pub fn select(&self, id: Option<i64>) -> Result<(), String> {
        if id.is_none() && !self.directory.join("history.sqlite3").is_file() {
            return Ok(());
        }
        self.access(|db| {
            // A missing target must leave the previous selection intact.
            if let Some(id) = id {
                db.query_row("SELECT 1 FROM conversations WHERE id=?1", [id], |_| Ok(()))?;
            }
            db.execute(
                "UPDATE selection SET conversation=?1 WHERE singleton=1",
                [id],
            )?;
            Ok(())
        })
    }

    pub fn begin(
        &self,
        conversation: Option<i64>,
        request: &str,
        user: &Message,
        runtime: &str,
        model: &str,
        files: &[Document],
    ) -> Result<(i64, Vec<Message>), String> {
        let sources = if files.is_empty() {
            None
        } else {
            Some(serde_json::to_string(&files.iter().map(|f| serde_json::json!({
                "name": f.name, "excerpt": f.excerpt, "text": f.text
            })).collect::<Vec<_>>()).map_err(|e| e.to_string())?)
        };
        let mut wire_user = user.clone();
        wire_user.content = with_sources(&user.content, sources.as_deref());
        if wire_user.content.len() > crate::chat::MAX_CONTEXT {
            return Err("The question and attached excerpts exceed the chat budget. Shorten the question or remove a file.".into());
        }
        let image = user
            .image
            .as_deref()
            .map(|data| {
                let (_, encoded) = data.split_once(',').ok_or("Invalid screenshot")?;
                STANDARD.decode(encoded).map_err(|_| "Invalid screenshot")
            })
            .transpose()?;
        self.access(|db| {
            let tx = db.transaction()?;
            let id = if let Some(id) = conversation {
                id
            } else {
                let words = user.content.split_whitespace().collect::<Vec<_>>().join(" ");
                let title: String = words.chars().take(88).collect();
                tx.execute("INSERT INTO conversations(title,updated) VALUES(?1,unixepoch())", [title])?;
                tx.last_insert_rowid()
            };
            projects::add_context(&tx, id, &mut wire_user.content)?;
            let mut context = prior_context(&tx, id, &wire_user)?;
            context.push(wire_user);
            tx.execute(
                "INSERT INTO turns(conversation,request,question,image,runtime,model)
                 VALUES(?1,?2,?3,?4,?5,?6)",
                params![id, request, user.content, image, runtime, model],
            )?;
            if let Some(sources) = sources {
                tx.execute("INSERT INTO turn_files(turn,sources) VALUES(?1,?2)", params![tx.last_insert_rowid(), sources])?;
            }
            tx.execute("UPDATE conversations SET updated=unixepoch() WHERE id=?1", [id])?;
            tx.execute("UPDATE selection SET conversation=?1 WHERE singleton=1", [id])?;
            tx.commit()?;
            Ok((id, context))
        })
    }

    pub fn finish(&self, request: &str, answer: &str, state: &str) -> Result<(), String> {
        self.access(|db| {
            db.execute(
                "UPDATE turns SET answer=?1,state=?2 WHERE request=?3 AND state='interrupted'",
                params![answer, state, request],
            )?;
            Ok(())
        })
    }

    pub fn search(&self, query: &str, limit: u8) -> Result<Vec<Match>, String> {
        if !self.directory.join("history.sqlite3").is_file() {
            return Ok(Vec::new());
        }
        let limit = usize::from(limit.clamp(1, 50));
        self.access(|db| {
            let read_match = |row: &rusqlite::Row<'_>| {
                Ok(Match {
                    id: row.get(0)?,
                    title: row.get(1)?,
                    preview: row.get(2)?,
                    updated: row.get(3)?,
                })
            };
            if query.trim().is_empty() {
                let mut q = db.prepare("SELECT id,title,COALESCE((SELECT substr(CASE WHEN answer='' THEN question ELSE answer END,1,160)
                    FROM turns WHERE conversation=c.id ORDER BY id DESC LIMIT 1),''),updated
                    FROM conversations c ORDER BY updated DESC,id DESC LIMIT ?1")?;
                return q.query_map([limit as i64], read_match)?.collect();
            }
            // Match prefix words literally, including Cyrillic. User punctuation is never FTS syntax.
            let terms = query.split(|c: char| !c.is_alphanumeric())
                .filter(|word| !word.is_empty())
                .take(24)
                .map(|word| format!("\"{word}\"*"))
                .collect::<Vec<_>>()
                .join(" AND ");
            if terms.is_empty() {
                return Ok(Vec::new());
            }
            let mut q = db.prepare("SELECT c.id,c.title,snippet(turn_search,-1,'','',' … ',18),c.updated
                FROM turn_search JOIN turns t ON t.id=turn_search.rowid JOIN conversations c ON c.id=t.conversation
                WHERE turn_search MATCH ?1 ORDER BY rank")?;
            let mut rows = Vec::new();
            let mut seen = HashSet::new();
            let mut projects=db.prepare("SELECT c.id,c.title,snippet(project_search,-1,'','',' … ',18),c.updated
                FROM project_search JOIN projects p ON p.id=project_search.rowid JOIN conversations c ON c.id=p.conversation
                WHERE project_search MATCH ?1 ORDER BY rank LIMIT ?2")?;
            for row in projects.query_map(params![terms,limit as i64],read_match)? {
                let mut item=row?;item.preview=format!("Project · {}",item.preview);seen.insert(item.id);rows.push(item);
            }
            if rows.len()==limit {return Ok(rows);}
            for row in q.query_map([terms], read_match)? {
                let item = row?;
                if seen.insert(item.id) {
                    rows.push(item);
                    if rows.len() == limit { break; }
                }
            }
            Ok(rows)
        })
    }

    pub fn page(&self, id: i64, before: Option<i64>) -> Result<Page, String> {
        self.access(|db| {
            let mut q = db.prepare(
                "SELECT id,question,answer,state,model,image IS NOT NULL,
                (SELECT json_group_array(json_extract(value,'$.name')) FROM json_each(f.sources))
                FROM turns LEFT JOIN turn_files f ON f.turn=turns.id
                WHERE conversation=?1 AND id<?2 ORDER BY id DESC LIMIT 13",
            )?;
            let mut turns = q
                .query_map(params![id, before.unwrap_or(i64::MAX)], |r| {
                    Ok(Turn {
                        id: r.get(0)?,
                        question: r.get(1)?,
                        answer: r.get(2)?,
                        state: r.get(3)?,
                        model: r.get(4)?,
                        has_image: r.get(5)?,
                        files: serde_json::from_str(&r.get::<_, String>(6)?).unwrap_or_default(),
                    })
                })?
                .collect::<rusqlite::Result<Vec<_>>>()?;
            let more = turns.len() > 12;
            turns.truncate(12);
            turns.reverse();
            Ok(Page { turns, more })
        })
    }

    pub fn delete(&self, id: i64) -> Result<(), String> {
        self.access(|db| {
            db.execute("DELETE FROM conversations WHERE id=?1", [id])?;
            Ok(())
        })
    }
}

fn prior_context(db: &Connection, id: i64, user: &Message) -> rusqlite::Result<Vec<Message>> {
    let mut q = db.prepare(
        "SELECT id,question,answer,image IS NOT NULL,f.sources FROM turns LEFT JOIN turn_files f ON f.turn=turns.id WHERE conversation=?1
        AND state IN ('done','stopped') AND answer<>'' ORDER BY id DESC LIMIT 5",
    )?;
    let mut rows = q.query([id])?;
    let mut reversed = Vec::new();
    let mut bytes = user.content.len();
    let mut images = usize::from(user.image.is_some());
    while let Some(row) = rows.next()? {
        let question = with_sources(&row.get::<_, String>(1)?, row.get::<_, Option<String>>(4)?.as_deref());
        let answer: String = row.get(2)?;
        bytes += question.len() + answer.len();
        if bytes > 16_000 {
            break;
        }
        let image = if row.get::<_, bool>(3)? && images < 2 {
            images += 1;
            let data: Vec<u8> = db.query_row(
                "SELECT image FROM turns WHERE id=?1",
                [row.get::<_, i64>(0)?],
                |r| r.get(0),
            )?;
            let mime = if data.starts_with(b"\x89PNG") {
                "png"
            } else {
                "jpeg"
            };
            Some(format!(
                "data:image/{mime};base64,{}",
                STANDARD.encode(data)
            ))
        } else {
            None
        };
        reversed.push(Message {
            role: "assistant".into(),
            content: answer,
            image: None,
        });
        reversed.push(Message {
            role: "user".into(),
            content: question,
            image,
        });
    }
    reversed.reverse();
    Ok(reversed)
}

#[cfg(test)]
mod tests {
    use super::*;
    use tempfile::tempdir;
    fn user(text: &str) -> Message {
        Message {
            role: "user".into(),
            content: text.into(),
            image: None,
        }
    }

    #[test]
    fn only_submitted_files_survive_restart_and_reenter_their_own_chat_context() {
        let temp = tempdir().unwrap();
        let path = temp.path().join("history");
        let archive = Archive::new(path.clone());
        let file = Document { id:4, name:"note.md".into(), text:"Birch-315".into(), excerpt:false };
        let question = user("Which code is in the note?");
        let (id, first) = archive.begin(None, "a", &question, "mock", "model", &[file]).unwrap();
        assert!(has_files(&first[0]) && first[0].content.contains("Birch-315"));
        archive.finish("a", "I have the note.", "done").unwrap();
        drop(archive);
        let archive = Archive::new(path);
        let page = archive.page(id, None).unwrap();
        assert_eq!(page.turns[0].question, question.content);
        assert_eq!(page.turns[0].files, ["note.md"]);
        let (_, next) = archive.begin(Some(id), "b", &user("Repeat the code."), "mock", "model", &[]).unwrap();
        assert!(next[0].content.contains("Birch-315"));
        let (_, new_chat) = archive.begin(None, "c", &user("New question"), "mock", "model", &[]).unwrap();
        assert_eq!(new_chat.len(), 1);
        assert!(!has_files(&new_chat[0]));
        archive.delete(id).unwrap();
        assert_eq!(archive.access(|db| db.query_row("SELECT COUNT(*) FROM turn_files", [], |r| r.get::<_,i64>(0))).unwrap(),0);
    }

    #[test]
    fn reopen_search_switch_and_delete_keep_chats_and_pixels_scoped_to_their_thread() {
        let root = tempdir().unwrap();
        let path = root.path().join("Conversations");
        let store = Archive::new(path.clone());
        assert!(store.selected().unwrap().is_none());
        assert!(!path.exists());
        let mut screenshot = user("Read the screenshot");
        screenshot.image = Some(format!(
            "data:image/jpeg;base64,{}",
            STANDARD.encode([255u8, 216, 255, 42])
        ));
        let (a, context) = store
            .begin(None, "one", &screenshot, "studio", "vision", &[])
            .unwrap();
        assert_eq!(context.len(), 1);
        store
            .finish("one", "The tag is Лаймовый-796", "done")
            .unwrap();
        store.select(None).unwrap();
        let (b, context) = store
            .begin(None, "two", &user("Unrelated chat"), "local", "text", &[])
            .unwrap();
        assert_eq!(context.len(), 1);
        store.finish("two", "Other output", "done").unwrap();
        drop(store);

        let store = Archive::new(path);
        assert_eq!(store.selected().unwrap(), Some(b));
        let hits = store.search("ЛАЙМО 796!", 10).unwrap();
        assert_eq!(hits.iter().map(|x| x.id).collect::<Vec<_>>(), [a]);
        assert!(hits[0].preview.contains("796"));
        assert!(store.search("()*", 10).unwrap().is_empty());
        store.select(Some(a)).unwrap();
        let (_, context) = store
            .begin(Some(a), "three", &user("Which tag?"), "studio", "vision", &[])
            .unwrap();
        assert_eq!(context.len(), 3);
        assert_eq!(context[0].image, screenshot.image);
        assert!(context[1].content.contains("796"));
        store.finish("three", "Лаймовый-796", "done").unwrap();
        assert_eq!(store.search("лаймовый", 10).unwrap().len(), 1);
        assert_eq!(store.page(a, None).unwrap().turns.len(), 2);
        store.delete(a).unwrap();
        assert_eq!(store.selected().unwrap(), None);
        assert!(store.search("796", 10).unwrap().is_empty());
        assert!(store.page(a, None).unwrap().turns.is_empty());
        assert_eq!(store.search("", 10).unwrap()[0].id, b);
        assert!(store.select(Some(a)).is_err());
    }

    #[test]
    fn histories_are_paged_context_is_bounded_and_redelivery_is_atomic() {
        let root = tempdir().unwrap();
        let store = Archive::new(root.path().join("chat"));
        let picture = Some(format!(
            "data:image/jpeg;base64,{}",
            STANDARD.encode([255u8, 216, 255])
        ));
        let mut thread = None;
        for n in 0..15 {
            let q = Message {
                image: picture.clone(),
                ..user(&format!("question {n}"))
            };
            let (id, context) = store
                .begin(thread, &format!("turn-{n}"), &q, "studio", "vision", &[])
                .unwrap();
            assert!(context.len() <= 11);
            assert!(context.iter().filter(|m| m.image.is_some()).count() <= 2);
            thread = Some(id);
            store
                .finish(&format!("turn-{n}"), &format!("answer {n}"), "done")
                .unwrap();
        }
        let id = thread.unwrap();
        let recent = store.page(id, None).unwrap();
        assert!(recent.more);
        assert_eq!(recent.turns.first().unwrap().question, "question 3");
        let older = store.page(id, Some(recent.turns[0].id)).unwrap();
        assert!(!older.more);
        assert_eq!(older.turns.len(), 3);
        assert!(store
            .begin(None, "turn-1", &user("duplicate"), "x", "x", &[])
            .is_err());
        assert_eq!(store.selected().unwrap(), Some(id));
        assert_eq!(store.search("", 50).unwrap().len(), 1);
        store
            .begin(thread, "long", &user("long"), "x", "x", &[])
            .unwrap();
        store.finish("long", &"я".repeat(9_000), "done").unwrap();
        let (_, context) = store
            .begin(thread, "small", &user("new"), "x", "x", &[])
            .unwrap();
        assert_eq!(context.len(), 1);
    }

    #[test]
    fn interrupted_failed_and_late_turns_never_leak_into_another_conversation() {
        let root = tempdir().unwrap();
        let store = Archive::new(root.path().join("chat"));
        let (old, _) = store
            .begin(None, "stale", &user("Earlier draft"), "x", "x", &[])
            .unwrap();
        assert_eq!(store.page(old, None).unwrap().turns[0].state, "interrupted");
        store.select(None).unwrap();
        let (current, _) = store
            .begin(None, "current", &user("new subject"), "x", "x", &[])
            .unwrap();
        store.finish("stale", "partial answer", "stopped").unwrap();
        store
            .finish("current", "failed completion", "error")
            .unwrap();
        assert_eq!(store.selected().unwrap(), Some(current));
        let (_, messages) = store
            .begin(Some(current), "retry", &user("retry"), "x", "x", &[])
            .unwrap();
        assert_eq!(messages.len(), 1);
        assert_eq!(store.search("partial", 10).unwrap()[0].id, old);
        store.select(Some(old)).unwrap();
        let (_, messages) = store
            .begin(Some(old), "follow", &user("continue"), "x", "x", &[])
            .unwrap();
        assert_eq!(messages[1].content, "partial answer");
    }
}
