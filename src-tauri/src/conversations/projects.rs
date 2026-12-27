//! Project briefs, tasks and command receipts share the local chat archive.
use super::Archive;
use rusqlite::{params, Connection, OptionalExtension};
use serde_json::{json, Value};
use std::path::{Path, PathBuf};

pub(super) const SCHEMA: &str = "
CREATE TABLE IF NOT EXISTS projects(id INTEGER PRIMARY KEY, folder TEXT NOT NULL UNIQUE, name TEXT NOT NULL,
    brief TEXT NOT NULL, conversation INTEGER UNIQUE REFERENCES conversations ON DELETE SET NULL);
CREATE TABLE IF NOT EXISTS project_instructions(project INTEGER PRIMARY KEY REFERENCES projects ON DELETE CASCADE,
    revision INTEGER NOT NULL, body TEXT NOT NULL, previous TEXT);
CREATE TABLE IF NOT EXISTS project_tasks(id INTEGER PRIMARY KEY, project INTEGER NOT NULL REFERENCES projects ON DELETE CASCADE,
    text TEXT NOT NULL, done INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS tasks_by_project ON project_tasks(project,id);
CREATE TABLE IF NOT EXISTS project_checks(id INTEGER PRIMARY KEY, project INTEGER NOT NULL REFERENCES projects ON DELETE CASCADE,
    command TEXT NOT NULL, state TEXT NOT NULL, started INTEGER NOT NULL, finished INTEGER, detail TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS checks_by_project ON project_checks(project,id);
CREATE VIRTUAL TABLE IF NOT EXISTS project_search USING fts5(name,brief,content=projects,content_rowid=id,tokenize='unicode61');
CREATE TRIGGER IF NOT EXISTS project_search_insert AFTER INSERT ON projects BEGIN
    INSERT INTO project_search(rowid,name,brief) VALUES(new.id,new.name,new.brief);
END;
CREATE TRIGGER IF NOT EXISTS project_search_edit AFTER UPDATE OF name,brief ON projects BEGIN
    INSERT INTO project_search(project_search,rowid,name,brief) VALUES('delete',old.id,old.name,old.brief);
    INSERT INTO project_search(rowid,name,brief) VALUES(new.id,new.name,new.brief);
END;
CREATE TRIGGER IF NOT EXISTS project_search_delete AFTER DELETE ON projects BEGIN
    INSERT INTO project_search(project_search,rowid,name,brief) VALUES('delete',old.id,old.name,old.brief);
END;";

fn valid_text(value: &str, max: usize, empty: bool) -> Result<String, String> {
    let value = value.trim();
    if (!empty && value.is_empty())
        || value.len() > max
        || value
            .chars()
            .any(|ch| ch.is_control() && ch != '\n' && ch != '\t')
    {
        return Err("Enter a shorter project name, brief or task.".into());
    }
    Ok(value.to_owned())
}

fn folder_path(folder: &str, create_missing: bool) -> Result<(PathBuf, bool), String> {
    let raw = Path::new(folder.trim());
    let path = if let Ok(suffix) = raw.strip_prefix("~") {
        PathBuf::from(std::env::var_os("HOME").ok_or("Could not resolve the home folder.")?)
            .join(suffix)
    } else {
        raw.to_owned()
    };
    if !path.is_absolute() {
        return Err("Enter an absolute path or one starting with ~/.".into());
    }
    if let Ok(real) = path.canonicalize() {
        return real
            .is_dir()
            .then_some((real, false))
            .ok_or_else(|| "Select a directory.".into());
    }
    if !create_missing {
        return Err("Choose an existing folder or enable Create folder.".into());
    }
    let parent = path
        .parent()
        .and_then(|p| p.canonicalize().ok())
        .filter(|p| p.is_dir())
        .ok_or("Choose an existing parent folder.")?;
    let target = parent.join(path.file_name().ok_or("Enter a new folder name.")?);
    let mut builder = std::fs::DirBuilder::new();
    #[cfg(unix)]
    {
        use std::os::unix::fs::DirBuilderExt;
        builder.mode(0o700);
    }
    match builder.create(&target) {
        Ok(()) => Ok((target, true)),
        Err(e)
            if e.kind() == std::io::ErrorKind::AlreadyExists
                && target.symlink_metadata().is_ok_and(|m| m.is_dir()) =>
        {
            Ok((target, false))
        }
        Err(e) => Err(format!("Could not create project folder: {e}")),
    }
}

fn clipped(input: &str, bytes: usize) -> &str {
    &input[..input.floor_char_boundary(bytes.min(input.len()))]
}

pub(super) fn add_context(
    db: &Connection,
    conversation: i64,
    question: &mut String,
) -> rusqlite::Result<()> {
    let Some((id, name, brief)) = db
        .query_row(
            "SELECT id,name,brief FROM projects WHERE conversation=?1",
            [conversation],
            |r| {
                Ok((
                    r.get::<_, i64>(0)?,
                    r.get::<_, String>(1)?,
                    r.get::<_, String>(2)?,
                ))
            },
        )
        .optional()?
    else {
        return Ok(());
    };
    let mut sql = db.prepare(
        "SELECT text FROM project_tasks WHERE project=?1 AND done=0 ORDER BY id LIMIT 5",
    )?;
    let tasks = sql
        .query_map([id], |r| r.get::<_, String>(0))?
        .collect::<rusqlite::Result<Vec<_>>>()?;
    // The absolute folder and test logs remain local. Only the current brief and open tasks travel with this chat.
    let prefix = "\n\nUser's saved project context\n";
    let remaining = crate::chat::MAX_CONTEXT.saturating_sub(question.len() + prefix.len());
    if remaining < 64 {
        return Ok(());
    }
    let mut context = format!("{name}\n{}", clipped(&brief, 1200));
    for task in tasks {
        context.push_str("\n• ");
        context.push_str(clipped(&task, 180));
    }
    question.push_str(prefix);
    question.push_str(clipped(&context, remaining));
    Ok(())
}

impl Archive {
    pub fn create_project(
        &self,
        folder: &str,
        name: &str,
        brief: &str,
        create_missing: bool,
    ) -> Result<i64, String> {
        let name = valid_text(name, 160, false)?;
        let brief = valid_text(brief, 4096, true)?;
        let (folder, created) = folder_path(folder, create_missing)?;
        #[cfg(unix)]
        let original = created.then(|| folder.symlink_metadata().ok()).flatten();
        let result = self.access(|db| {
            let tx = db.transaction()?;
            let path = folder
                .to_str()
                .ok_or(rusqlite::Error::InvalidPath(folder.clone()))?;
            if tx.query_row(
                "SELECT EXISTS(SELECT 1 FROM projects WHERE folder=?1)",
                [path],
                |r| r.get::<_, bool>(0),
            )? {
                return Ok(None);
            }
            tx.execute(
                "INSERT INTO conversations(title,updated) VALUES(?1,unixepoch())",
                [&name],
            )?;
            let chat = tx.last_insert_rowid();
            tx.execute(
                "INSERT INTO projects(folder,name,brief,conversation) VALUES(?1,?2,?3,?4)",
                params![path, name, brief, chat],
            )?;
            let id = tx.last_insert_rowid();
            tx.commit()?;
            Ok(Some(id))
        });
        #[cfg(unix)]
        if result.is_err() {
            use std::os::unix::fs::MetadataExt;
            if original
                .zip(folder.symlink_metadata().ok())
                .is_some_and(|(a, b)| a.dev() == b.dev() && a.ino() == b.ino())
            {
                let _ = std::fs::remove_dir(&folder);
            }
        }
        result?.ok_or_else(|| "That folder already has a project.".into())
    }

    pub fn project_list(&self) -> Result<Vec<Value>, String> {
        self.access(|db|{
            let mut sql=db.prepare("SELECT p.id,p.name,p.folder,COUNT(t.id),COALESCE(SUM(t.done),0) FROM projects p
                LEFT JOIN project_tasks t ON t.project=p.id GROUP BY p.id ORDER BY p.name COLLATE NOCASE,p.id")?;
            let rows=sql.query_map([],|r|Ok(json!({"id":r.get::<_,i64>(0)?,"name":r.get::<_,String>(1)?,
                "folder":r.get::<_,String>(2)?,"tasks":r.get::<_,i64>(3)?,"done":r.get::<_,i64>(4)?})))?;
            rows.collect()
        })
    }

    pub fn project(&self, id: i64) -> Result<Value, String> {
        self.access(|db|{
            let tx=db.transaction()?;
            let (name,brief,folder,conversation)=tx.query_row("SELECT name,brief,folder,conversation FROM projects WHERE id=?1",[id],
                |r|Ok((r.get::<_,String>(0)?,r.get::<_,String>(1)?,r.get::<_,String>(2)?,r.get::<_,Option<i64>>(3)?)))?;
            let mut steps=tx.prepare("SELECT id,text,done FROM project_tasks WHERE project=?1 ORDER BY id")?;
            let tasks=steps.query_map([id],|r|Ok(json!({"id":r.get::<_,i64>(0)?,"text":r.get::<_,String>(1)?,"done":r.get::<_,bool>(2)?})))?.collect::<rusqlite::Result<Vec<_>>>()?;
            let mut history=tx.prepare("SELECT id,command,state,started,finished,detail FROM project_checks WHERE project=?1 ORDER BY id DESC LIMIT 10")?;
            let checks=history.query_map([id],|r|Ok(json!({"id":r.get::<_,i64>(0)?,"command":r.get::<_,String>(1)?,
                "state":r.get::<_,String>(2)?,"started":r.get::<_,i64>(3)?,"finished":r.get::<_,Option<i64>>(4)?,"detail":r.get::<_,String>(5)?})))?.collect::<rusqlite::Result<Vec<_>>>()?;
            let rules=tx.query_row("SELECT revision,body,previous IS NOT NULL FROM project_instructions WHERE project=?1",
                [id], |r|Ok((r.get::<_,i64>(0)?,r.get::<_,String>(1)?,r.get::<_,bool>(2)?))).optional()?.unwrap_or_default();
            Ok(json!({"id":id,"name":name,"brief":brief,"folder":folder,"conversation":conversation,"tasks":tasks,"checks":checks,
                "instructions":{"revision":rules.0,"text":rules.1,"canUndo":rules.2}}))
        })
    }

    pub fn project_instructions(
        &self,
        id: i64,
        revision: i64,
        text: Option<&str>,
    ) -> Result<(), String> {
        let value = text.map(|s| valid_text(s, 2048, true)).transpose()?;
        if value.as_ref().is_some_and(|s| s.chars().count() > 512) {
            return Err("Project instructions can contain up to 512 characters.".into());
        }
        let changed=self.access(|db|{
            let tx=db.transaction()?;
            // One version counter covers Save and Undo. A delayed editor cannot overwrite a newer choice.
            let accepted=if let Some(value)=value {
                tx.execute("INSERT OR IGNORE INTO project_instructions(project,revision,body)
                    SELECT id,0,'' FROM projects WHERE id=?1",[id])?;
                tx.execute("UPDATE project_instructions SET previous=body,body=?3,revision=revision+1
                    WHERE project=?1 AND revision=?2 AND body!=?3",params![id,revision,value])?==1 ||
                tx.query_row("SELECT EXISTS(SELECT 1 FROM project_instructions WHERE project=?1 AND revision=?2 AND body=?3)",
                    params![id,revision,value],|r|r.get(0))?
            } else {
                tx.execute("UPDATE project_instructions SET body=previous,previous=NULL,revision=revision+1
                    WHERE project=?1 AND revision=?2 AND previous IS NOT NULL",params![id,revision])?==1
            };
            tx.commit()?;
            Ok(accepted)
        })?;
        if changed {
            Ok(())
        } else {
            Err("Project instructions changed. Review the saved version before editing.".into())
        }
    }

    pub fn apply_project_instructions(
        &self,
        conversation: Option<i64>,
        prompt: &mut String,
    ) -> Result<(), String> {
        let Some(id) = conversation else {
            return Ok(());
        };
        let body = self.access(|db| {
            db.query_row(
                "SELECT i.body FROM project_instructions i JOIN projects p
            ON p.id=i.project WHERE p.conversation=?1 AND i.body!=''",
                [id],
                |r| r.get::<_, String>(0),
            )
            .optional()
        })?;
        if let Some(body) = body {
            prompt.push_str("\n\nThe user saved these instructions for this project:\n");
            prompt.push_str(&body);
        }
        Ok(())
    }

    pub fn project_brief(&self, id: i64, brief: &str) -> Result<(), String> {
        let brief = valid_text(brief, 4096, true)?;
        self.access(|db| {
            db.execute(
                "UPDATE projects SET brief=?1 WHERE id=?2",
                params![brief, id],
            )
        })
        .and_then(|n| {
            if n == 1 {
                Ok(())
            } else {
                Err("Project no longer exists.".into())
            }
        })
    }

    pub fn project_task(&self, id: i64, text: &str) -> Result<(), String> {
        let text = valid_text(text, 512, false)?;
        let added = self.access(|db| {
            db.execute(
                "INSERT INTO project_tasks(project,text)
            SELECT id,?2 FROM projects WHERE id=?1",
                params![id, text],
            )
        })?;
        if added == 0 {
            return Err("That project is unavailable.".into());
        }
        Ok(())
    }

    pub fn project_mark(&self, id: i64, task: i64, done: bool) -> Result<(), String> {
        self.access(|db| {
            db.execute(
                "UPDATE project_tasks SET done=?1 WHERE id=?2 AND project=?3",
                params![done, task, id],
            )
        })
        .and_then(|n| {
            if n == 1 {
                Ok(())
            } else {
                Err("That task is no longer in this project.".into())
            }
        })
    }

    pub fn project_conversation(&self, id: i64) -> Result<i64, String> {
        self.access(|db| {
            let tx = db.transaction()?;
            let (chat, name) = tx.query_row(
                "SELECT conversation,name FROM projects WHERE id=?1",
                [id],
                |r| Ok((r.get::<_, Option<i64>>(0)?, r.get::<_, String>(1)?)),
            )?;
            if let Some(chat) = chat {
                return Ok(chat);
            }
            tx.execute(
                "INSERT INTO conversations(title,updated) VALUES(?1,unixepoch())",
                [name],
            )?;
            let chat = tx.last_insert_rowid();
            tx.execute(
                "UPDATE projects SET conversation=?1 WHERE id=?2",
                params![chat, id],
            )?;
            tx.commit()?;
            Ok(chat)
        })
    }

    pub fn start_check(&self, id: i64, command: &str) -> Result<i64, String> {
        self.access(|db|{
            db.execute("INSERT INTO project_checks(project,command,state,started) VALUES(?1,?2,'running',unixepoch())",params![id,command])?;
            Ok(db.last_insert_rowid())
        })
    }

    pub fn finish_check(&self, id: i64, state: &str, detail: &str) -> Result<(), String> {
        self.access(|db|{
            db.execute("UPDATE project_checks SET state=?1,detail=?2,finished=unixepoch() WHERE id=?3 AND state='running'",params![state,clipped(detail,4096),id])?;
            Ok(())
        })
    }

    pub fn recover_checks(&self) -> Result<(), String> {
        if !self.directory.join("history.sqlite3").is_file() {
            return Ok(());
        }
        self.access(|db| db.execute("UPDATE project_checks SET state='interrupted',finished=unixepoch() WHERE state='running'",[]).map(|_|()))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::chat::Message;
    #[test]
    fn saved_instructions_apply_to_only_the_linked_chat_and_undo_survives_reopen() {
        let root = tempfile::tempdir().unwrap();
        let archive = Archive::new(root.path().join("history"));
        let id = archive
            .create_project(root.path().to_str().unwrap(), "Example", "", false)
            .unwrap();
        let chat = archive.project_conversation(id).unwrap();
        let prompt = |storage: &Archive, thread: Option<i64>| {
            let mut p = "Profile instructions.".to_string();
            storage.apply_project_instructions(thread, &mut p).unwrap();
            p
        };
        archive
            .project_instructions(id, 0, Some("Use metric units."))
            .unwrap();
        assert_eq!(archive.project(id).unwrap()["instructions"]["revision"], 1);
        archive
            .project_instructions(id, 1, Some("Use metric units."))
            .unwrap();
        assert!(archive.project_instructions(id, 0, Some("stale")).is_err());
        archive
            .project_instructions(id, 1, Some("Use SI units."))
            .unwrap();
        assert!(!prompt(&archive, None).contains("SI units"));
        assert!(!prompt(&archive, Some(chat + 1)).contains("SI units"));
        drop(archive);
        let restored = Archive::new(root.path().join("history"));
        assert!(prompt(&restored, Some(chat)).ends_with("Use SI units."));
        restored.project_instructions(id, 2, None).unwrap();
        assert!(prompt(&restored, Some(chat)).ends_with("Use metric units."));
        assert!(restored.project_instructions(id, 3, None).is_err());
        assert!(restored
            .project_instructions(id, 3, Some(&"я".repeat(513)))
            .is_err());
        restored.project_instructions(id, 3, Some("")).unwrap();
        assert_eq!(prompt(&restored, Some(chat)), "Profile instructions.");
    }
    #[test]
    fn writable_briefs_tasks_and_checkpoints_survive_restart_and_scope_each_chat() {
        let dir = tempfile::tempdir().unwrap();
        let a = dir.path().join("site");
        let b = dir.path().join("other");
        std::fs::create_dir(&a).unwrap();
        std::fs::create_dir(&b).unwrap();
        let data = dir.path().join("history");
        let archive = Archive::new(data.clone());
        let id = archive
            .create_project(
                a.to_str().unwrap(),
                "Portfolio",
                "Use a jade backdrop",
                false,
            )
            .unwrap();
        assert!(archive
            .create_project(a.to_str().unwrap(), "Duplicate", "", false)
            .is_err());
        let other = archive
            .create_project(b.to_str().unwrap(), "Second", "Copper project", false)
            .unwrap();
        let chat = archive.project_conversation(id).unwrap();
        archive.project_task(id, "Add a contact panel").unwrap();
        let task = archive.project(id).unwrap()["tasks"][0]["id"]
            .as_i64()
            .unwrap();
        assert!(archive.project_mark(other, task, true).is_err());
        assert_eq!(archive.search("jade", 10).unwrap()[0].id, chat);
        archive.project_brief(id, "Use a silver backdrop").unwrap();
        assert!(archive.search("jade", 10).unwrap().is_empty());
        assert_eq!(archive.search("silver", 10).unwrap().len(), 1);
        let question = Message {
            role: "user".into(),
            content: "What is next?".into(),
            image: None,
        };
        let (_, bound) = archive
            .begin(Some(chat), "p1", &question, "gguf", "test", &[])
            .unwrap();
        assert!(
            bound[0].content.contains("silver") && bound[0].content.contains("Add a contact panel")
        );
        assert!(!bound[0].content.contains(a.to_str().unwrap()));
        archive
            .finish("p1", "I will prepare the contact panel.", "done")
            .unwrap();
        assert_eq!(
            archive.page(chat, None).unwrap().turns[0].question,
            "What is next?"
        );
        archive.project_mark(id, task, true).unwrap();
        let (_, other_turn) = archive
            .begin(
                Some(archive.project_conversation(other).unwrap()),
                "p2",
                &question,
                "gguf",
                "test",
                &[],
            )
            .unwrap();
        assert!(
            other_turn[0].content.contains("Copper") && !other_turn[0].content.contains("silver")
        );
        let (_, plain) = archive
            .begin(None, "ordinary", &question, "gguf", "test", &[])
            .unwrap();
        assert_eq!(plain[0].content, question.content);
        let check = archive.start_check(id, "fixture").unwrap();
        drop(archive);
        let reopened = Archive::new(data);
        reopened.recover_checks().unwrap();
        reopened
            .finish_check(check, "passed", "late old result")
            .unwrap();
        let saved = reopened.project(id).unwrap();
        assert_eq!(saved["checks"][0]["state"], "interrupted");
        assert_eq!(saved["tasks"][0]["done"], true);
        reopened.delete(chat).unwrap();
        assert!(reopened.search("silver", 10).unwrap().is_empty());
        let fresh = reopened.project_conversation(id).unwrap();
        assert!(reopened.page(fresh, None).unwrap().turns.is_empty());
        assert_eq!(
            reopened.project(id).unwrap()["brief"],
            "Use a silver backdrop"
        );
    }

    #[test]
    fn a_new_workspace_is_explicit_and_an_existing_folder_keeps_its_files() {
        let dir = tempfile::tempdir().unwrap();
        let archive = Archive::new(dir.path().join("history"));
        let folder = dir.path().join("website");
        let path = folder.to_str().unwrap();
        assert!(archive
            .create_project(path, "Demo", "brief", false)
            .is_err());
        assert!(archive.create_project(path, "", "brief", true).is_err());
        assert!(!folder.exists());
        let id = archive.create_project(path, "Demo", "brief", true).unwrap();
        assert!(folder.is_dir());
        std::fs::write(folder.join("mine.txt"), "keep").unwrap();
        assert!(archive
            .create_project(path, "Again", "brief", true)
            .is_err());
        assert_eq!(
            std::fs::read_to_string(folder.join("mine.txt")).unwrap(),
            "keep"
        );
        assert_eq!(archive.project(id).unwrap()["name"], "Demo");
    }

    #[test]
    fn context_respects_long_questions_and_unicode_boundaries() {
        let dir = tempfile::tempdir().unwrap();
        let archive = Archive::new(dir.path().join("history"));
        let id = archive
            .create_project(
                dir.path().to_str().unwrap(),
                "Исследование",
                &"Я".repeat(1900),
                false,
            )
            .unwrap();
        let chat = archive.project_conversation(id).unwrap();
        let raw = "я".repeat((crate::chat::MAX_CONTEXT - 333) / 2);
        let msg = Message {
            role: "user".into(),
            content: raw.clone(),
            image: None,
        };
        let (_, context) = archive
            .begin(Some(chat), "bounded", &msg, "test", "test", &[])
            .unwrap();
        assert!(context[0].content.starts_with(&raw));
        assert!(context[0].content.contains("Исследование"));
        assert!(context[0].content.len() <= crate::chat::MAX_CONTEXT);
    }
}
