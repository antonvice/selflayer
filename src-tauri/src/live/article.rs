// One article per Live activation. A failed selection invalidates the prior article.
use super::{
    plan::{self, Plan, Step},
    Outcome, Process,
};
use base64::{engine::general_purpose::STANDARD, Engine};
use regex::Regex;
use serde_json::{json, Value};
use std::{
    process::Command,
    sync::{
        atomic::{AtomicU64, Ordering},
        LazyLock, Mutex,
    },
    time::Duration,
};
use tauri::{AppHandle, Emitter, Manager, WebviewWindow};

#[derive(Default)]
pub struct Session {
    target: Value,
    blocked: bool,
    report: Value,
    saved: bool,
}

#[derive(PartialEq, Debug)]
pub enum Task {
    Verify,
    Current,
    Note,
    Draft,
    Image,
    Review,
}

pub fn intent(text: &str) -> Option<Task> {
    static NOTE: LazyLock<Regex> = LazyLock::new(|| {
        Regex::new(
        r"^(?:(?:in notes[, ]+)?(?:write|save|add|put) (?:the )?(?:(?:link to )?(?:verification|article|post|report)(?: link)?(?: and (?:the )?(?:article|post|verification|report)(?: link)?)?|both links|it|this)(?: (?:to|in) (?:apple )?notes)?)$"
    ).unwrap()
    });
    static DRAFT: LazyLock<Regex> = LazyLock::new(|| {
        Regex::new(
        r"^(?:go to (?:my )?(?:linkedin|linked in)[, ]+(?:and )?){0,2}(?:draft|write|create|prepare|make) (?:a |an |the )?(?:(?:linkedin|linked in) )?post(?: (?:about|for) (?:it|this|the article|this article|linkedin))?(?: (?:with|and generate) an image)?$"
    ).unwrap()
    });
    let s = plan::normalize(text);
    Some(match s.as_str() {
        "verify this tab" | "verify the current tab" | "проверь текущую вкладку" => {
            Task::Current
        }
        "verify it with reality check"
        | "use reality check"
        | "run the reality check extension"
        | "verify it"
        | "run reality check on this article"
        | "run reality check on it"
        | "run the article verification extension"
        | "fact-check this article"
        | "verify this"
        | "verify the article"
        | "verify this article"
        | "fact check it"
        | "fact check this article"
        | "run reality check"
        | "run the verification extension"
        | "run my verification extension"
        | "check the claims"
        | "проверь статью"
        | "проверь факты" => Task::Verify,
        "сохрани ссылки в заметки" | "сохрани в заметки" => {
            Task::Note
        }
        _ if (s.contains(" notes") || s.starts_with("in notes ")) && NOTE.is_match(&s) => {
            Task::Note
        }
        "напиши пост в linkedin" | "напиши пост об этом" => Task::Draft,
        _ if DRAFT.is_match(&s) && s.ends_with(" an image") => Task::Image,
        _ if DRAFT.is_match(&s) => Task::Draft,
        "generate an image and post the post with an image and the link to verification"
        | "generate an image"
        | "generate an image for the post"
        | "add an image"
        | "сделай картинку" => Task::Image,
        "show the draft"
        | "post it"
        | "publish it"
        | "open the draft"
        | "post it on linkedin"
        | "post the post with an image and the link to verification" => Task::Review,
        _ => return None,
    })
}

fn worker(body: Value, id: u64, active: &AtomicU64) -> Result<Value, String> {
    if active.load(Ordering::SeqCst) != id {
        return Err("Cancelled".into());
    }
    let mut cmd = Command::new("/usr/bin/python3");
    cmd.arg("-IB")
        .arg(crate::engine::setup_script("live_article.py"));
    Process::start_command(cmd)?.request(body, id, active, Duration::from_secs(155))
}

impl Session {
    pub fn begin(&mut self, plan: &Plan) {
        if plan
            .steps
            .iter()
            .any(|step| matches!(step, Step::Find(_) | Step::Tab(_) | Step::OtherTab(true)))
        {
            *self = Self {
                blocked: true,
                ..Default::default()
            };
        }
    }

    pub fn select(&mut self, target: Value) {
        if self.target != target {
            *self = Self {
                target,
                ..Default::default()
            };
        }
        self.blocked = false;
    }

    fn expected(&self) -> Result<Value, String> {
        if self.blocked {
            Err("Select an article first or say “Verify this tab”.".into())
        } else {
            Ok(self.target.clone())
        }
    }

    pub fn request(&self, plan: &Plan, app: &AppHandle) -> Result<Value, String> {
        let mut request = json!(plan);
        if matches!(
            plan.steps.as_slice(),
            [Step::Page { kind, .. }] if kind == "sources"
        ) {
            request["expected"] = self.expected()?;
        }
        // Chrome owns identity. Punk Bar can suggest a URL from permitted page text.
        if let Some(Step::Find(query)) = plan.steps.iter().find(|s| matches!(s, Step::Find(_))) {
            let service = app.state::<crate::launcher::Service>();
            let rows = tauri::async_runtime::block_on(async {
                tokio::time::timeout(
                    Duration::from_millis(350),
                    service.request(app, json!({"op":"lexical","source":"tabs","query":query})),
                )
                .await
            });
            if let Ok(Ok(rows)) = rows {
                if let Some(tabs) = rows["tabs"].as_array() {
                    request["indexed"] = json!(tabs
                        .iter()
                        .filter_map(|row| row["path"].as_str())
                        .collect::<Vec<_>>());
                }
            }
        }
        Ok(request)
    }

    pub fn handle(
        &mut self,
        task: Task,
        scene: Option<super::Scene>,
        app: &AppHandle,
        id: u64,
        active: &AtomicU64,
    ) -> Result<Outcome, String> {
        if matches!(task, Task::Verify | Task::Current) {
            let expected = if task == Task::Current {
                Value::Null
            } else {
                self.expected()?
            };
            *self = Self {
                blocked: true,
                ..Default::default()
            };
            let mut screen = match scene {
                Some(rx) => rx.recv().map_err(|_| "Window observation stopped.")??,
                None => super::screen(id, active)?,
            };
            let tab = screen.request(
                json!({"plan":{"steps":[{"page":{"kind":"article","label":""}}],"expected":expected}}),
                id,active,Duration::from_secs(15))?;
            drop(screen);
            let url = tab["target"]["url"]
                .as_str()
                .ok_or("Chrome did not identify the article.")?;
            self.select(tab["target"].clone());
            self.report = worker(json!({"op":"verify","url":url}), id, active)?;
            return Ok(Outcome::Answer(format!(
                "{}\n{}\nSay “Save both links to Notes” or “Draft a LinkedIn post”.",
                self.report["title"].as_str().unwrap_or("Reality Check"),
                self.report["summary"].as_str().unwrap_or_default()
            )));
        }
        drop(scene);
        let report = &mut self.report;
        let link = report["report"]
            .as_str()
            .ok_or("Say “Verify this article” first.")?;
        if task == Task::Note {
            if self.saved {
                return Ok(Outcome::Action("Already saved to Notes".into()));
            }
            #[cfg(target_os = "macos")]
            {
                let text = format!(
                    "Article\n{}\n\nReality Check · local report\n{}\n\n{}",
                    report["url"].as_str().ok_or("Missing article link")?,
                    link,
                    report["summary"].as_str().unwrap_or_default()
                );
                crate::mac_actions::helper_request(
                    json!({"kind":"article_note","title":report["title"],"text":text}),
                    id,
                    active,
                    Duration::from_secs(90),
                )?;
                self.saved = true;
                return Ok(Outcome::Action("Saved both links to Notes".into()));
            }
            #[cfg(not(target_os = "macos"))]
            return Err("Notes requires macOS.".into());
        }
        if report["draft"].is_null() {
            if task == Task::Review {
                return Err("Draft a LinkedIn post first.".into());
            }
            let result = worker(json!({"op":"draft","article":report}), id, active)?;
            report["draft"] = result["draft"].clone();
            report["writer"] = result["writer"].clone();
        }
        if task == Task::Image {
            let result = worker(json!({"op":"image","title":report["title"]}), id, active);
            report["image"] = result.unwrap_or_default()["image"].clone();
        }
        if active.load(Ordering::SeqCst) != id {
            return Err("Cancelled".into());
        }
        show(app, report)?;
        if task == Task::Image && !report["image"].is_string() {
            return Ok(Outcome::Action(
                "Studio image unavailable. Kept the local cover.".into(),
            ));
        }
        Ok(Outcome::Action(
            "Review the draft and image. Nothing published.".into(),
        ))
    }
}

#[derive(Default)]
pub struct Review(Mutex<Value>);

fn show(app: &AppHandle, data: &Value) -> Result<(), String> {
    *app.state::<Review>().0.lock().unwrap() = data.clone();
    let window = match app.get_webview_window("article") {
        Some(w) => w,
        None => tauri::WebviewWindowBuilder::new(
            app,
            "article",
            tauri::WebviewUrl::App("article.html".into()),
        )
        .title("Selflayer · Article studio")
        .inner_size(930., 635.)
        .min_inner_size(440., 460.)
        .prevent_overflow_with_margin(tauri::LogicalSize::new(24., 48.))
        .center()
        .build()
        .map_err(|e| e.to_string())?,
    };
    window
        .show()
        .and_then(|_| window.set_focus())
        .and_then(|_| window.emit("article-ready", ()))
        .map_err(|e| e.to_string())
}

#[tauri::command]
pub async fn article_review(
    window: WebviewWindow,
    op: String,
    text: Option<String>,
    png: Option<String>,
) -> Result<Value, String> {
    if window.label() != "article" {
        return Err("Open the article review.".into());
    }
    let app = window.app_handle();
    let data = app.state::<Review>().0.lock().unwrap().clone();
    match op.as_str() {
        "read" => return Ok(data),
        "report" => {
            tauri::async_runtime::spawn_blocking(|| {
                worker(json!({"op":"ready"}), 0, &AtomicU64::new(0))
            })
            .await
            .map_err(|e| e.to_string())??;
            let link = data["report"]
                .as_str()
                .filter(|v| v.starts_with("http://127.0.0.1:31765/r/"))
                .ok_or("No local report")?;
            Command::new("/usr/bin/open")
                .arg(link)
                .spawn()
                .map_err(|e| e.to_string())?;
        }
        "image" => {
            let bytes = STANDARD
                .decode(png.filter(|v| v.len() < 8_000_000).ok_or("Missing PNG")?)
                .map_err(|_| "Invalid image")?;
            if !bytes.starts_with(b"\x89PNG\r\n\x1a\n") {
                return Err("Invalid PNG".into());
            }
            let file = tempfile::Builder::new()
                .prefix("Selflayer-article-")
                .suffix(".png")
                .tempfile_in(app.path().download_dir().map_err(|e| e.to_string())?)
                .map_err(|e| e.to_string())?;
            std::io::Write::write_all(&mut file.as_file(), &bytes).map_err(|e| e.to_string())?;
            let (_, path) = file.keep().map_err(|e| e.to_string())?;
            Command::new("/usr/bin/open")
                .arg("-R")
                .arg(path)
                .spawn()
                .map_err(|e| e.to_string())?;
        }
        #[cfg(target_os = "macos")]
        "copy" | "linkedin" => {
            let copy = text
                .filter(|v| !v.trim().is_empty() && v.chars().count() <= 3000)
                .ok_or("Use 1–3,000 characters.")?;
            if copy.contains("127.0.0.1") || copy.contains("localhost") {
                return Err("Remove the private report link before sharing.".into());
            }
            crate::mac_actions::launcher_copy(copy)?;
            if op == "linkedin" {
                Command::new("/usr/bin/open")
                    .args(["-a", "Google Chrome", "https://www.linkedin.com/feed/"])
                    .spawn()
                    .map_err(|e| e.to_string())?;
            }
        }
        _ => return Err("Unknown article action.".into()),
    }
    Ok(Value::Null)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn article_actions_require_explicit_requests() {
        for (text, task) in [
            ("Can you run Reality Check?", Task::Verify),
            (
                "Okay, now in Notes write the link to verification and the post.",
                Task::Note,
            ),
            ("Save both links to Notes", Task::Note),
            (
                "Go to LinkedIn, go to my LinkedIn and write a post about it.",
                Task::Draft,
            ),
            ("Generate an image", Task::Image),
            ("Draft a LinkedIn post with an image", Task::Image),
            ("Publish it", Task::Review),
        ] {
            assert_eq!(intent(text), Some(task), "{text}");
        }
        for text in [
            "Why verify it?",
            "Don't run Reality Check",
            "Click verify it",
            "What did I save in Notes?",
        ] {
            assert_eq!(intent(text), None);
        }
    }

    #[test]
    fn failed_navigation_cannot_reuse_the_last_report() {
        let mut ctx = Session::default();
        ctx.select(json!({"tab_id":"1"}));
        ctx.report = json!({"report":"one"});
        ctx.begin(
            &plan::parse("Find the tab about neuroscience")
                .unwrap()
                .unwrap(),
        );
        assert!(ctx.expected().is_err());
        assert!(ctx.report.is_null());
        ctx.select(json!({"tab_id":"2"}));
        assert_eq!(ctx.expected().unwrap()["tab_id"], "2");
    }
}
