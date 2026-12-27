// Live approvals are single-use replies to an executing worker. The webview
// can answer the current request, never enqueue an action or choose a target.
use crate::{AppState, Control};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::sync::{
    atomic::{AtomicU64, Ordering},
    mpsc, Mutex,
};
use std::time::{Duration, Instant};
use tauri::{AppHandle, Emitter, Manager, WebviewWindow};

#[derive(Default, Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Autonomy {
    #[default]
    ReadOnly,
    AskChanges,
    AskDeletes,
    Full,
}

#[derive(Debug, PartialEq)]
enum Verdict {
    Allow,
    Ask,
    Block,
}

impl Autonomy {
    fn check(self, effect: &str) -> Verdict {
        use Verdict::*;
        match effect {
            "read" => Allow,
            "write" | "delete" | "visual" => match self {
                Self::ReadOnly => Block,
                Self::AskChanges => Ask,
                _ if effect == "visual" => Ask,
                Self::AskDeletes if effect != "write" => Ask,
                _ => Allow,
            },
            _ => Block,
        }
    }
}

#[derive(Default)]
pub struct Desk {
    pub pause:std::sync::atomic::AtomicBool,
    serial: AtomicU64,
    pending: Mutex<Option<(u64, mpsc::Sender<bool>)>>,
}

#[tauri::command]
pub fn companion_reply(window: WebviewWindow, token: u64, allow: bool) -> Result<(), String> {
    if window.label() != "companion" {
        return Err("Island only".into());
    }
    let app = window.app_handle();
    if token==0 && allow {
        return app.state::<AppState>().tx.send(Control::PauseTask).map_err(|_| "Live stopped".into());
    }
    if token == 0 && !allow {
        return app
            .state::<AppState>()
            .tx
            .send(Control::StopAmbient)
            .map_err(|_| "Live stopped".into());
    }
    let desk = app.state::<Desk>();
    let mut slot = desk.pending.lock().unwrap();
    if slot.as_ref().is_some_and(|(id, _)| *id == token) {
        let _ = slot.take().unwrap().1.send(allow);
        return Ok(());
    }
    Err("This request expired.".into())
}

pub fn checkpoint(app: &AppHandle, id: u64, mut step: Value) -> Result<Value, String> {
    let state = app.state::<AppState>();
    let current = || state.generation.load(Ordering::SeqCst) == id;
    if !current() {
        return Err("Cancelled".into());
    }
    let autonomy = state.status.lock().unwrap().settings.autonomy;
    let effect = step["effect"].as_str().unwrap_or_default();
    let desk = app.state::<Desk>();
    match autonomy.check(effect) {
        Verdict::Block => {
            return Err("Read only · change Live autonomy in Settings to allow changes.".into())
        }
        Verdict::Allow => {
            let _ = app.emit_to("companion", "live-step", step);
            return Ok(json!("continue"));
        }
        Verdict::Ask => {}
    }
    let token = desk.serial.fetch_add(1, Ordering::Relaxed) + 1;
    let (tx, rx) = mpsc::channel();
    *desk.pending.lock().unwrap() = Some((token, tx));
    step["token"] = json!(token);
    let seconds=step["remaining"].as_u64().unwrap_or(30).min(30);
    let _ = app.emit_to("companion", "live-step", step);
    let deadline = Instant::now() + Duration::from_secs(seconds);
    let result = loop {
        if desk.pause.load(Ordering::SeqCst) {break Err("Approval interrupted.".into());}
        if !current() {
            break Err("Cancelled".into());
        }
        if Instant::now() >= deadline {
            break Err("Approval expired. Action skipped.".into());
        }
        match rx.recv_timeout(Duration::from_millis(80)) {
            Ok(true) if current() => break Ok(json!("approved")),
            Err(mpsc::RecvTimeoutError::Timeout) => continue,
            _ => break Err("Action cancelled.".into()),
        }
    };
    let mut slot = desk.pending.lock().unwrap();
    if slot.as_ref().is_some_and(|(n, _)| *n == token) {
        slot.take();
    }
    let _ = app.emit_to("companion", "live-clear", token);
    result
}

pub fn permit(app: &AppHandle, id: u64, effect: &str, label: &str) -> Result<(), String> {
    checkpoint(app, id, json!({"effect":effect, "label":label})).map(|_| ())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn permissions_are_conservative() {
        use Autonomy::*;
        use Verdict::*;
        assert_eq!(Autonomy::default(), ReadOnly);
        for (level, expected) in [
            (ReadOnly, [Allow, Block, Block]),
            (AskChanges, [Allow, Ask, Ask]),
            (AskDeletes, [Allow, Allow, Ask]),
            (Full, [Allow, Allow, Allow]),
        ] {
            assert_eq!(
                ["read", "write", "delete"].map(|k| level.check(k)),
                expected
            );
            assert_eq!(level.check("unknown"), Block);
            assert_eq!(
                level.check("visual"),
                if level == ReadOnly { Block } else { Ask }
            );
        }
    }
}

pub fn dictation_style(app: &AppHandle) -> Option<&'static str> {
    if !app
        .state::<AppState>()
        .status
        .lock()
        .unwrap()
        .settings
        .app_style
    {
        return None;
    }
    let id = objc2_app_kit::NSWorkspace::sharedWorkspace()
        .frontmostApplication()?
        .bundleIdentifier()?;
    match id.to_string().as_str() {
        "com.apple.mail" | "com.microsoft.Outlook" => Some("mail"),
        "com.apple.MobileSMS"
        | "com.tinyspeck.slackmacgap"
        | "ru.keepcoder.Telegram"
        | "com.hnc.Discord" => Some("chat"),
        "com.apple.Terminal"
        | "com.googlecode.iterm2"
        | "com.microsoft.VSCode"
        | "com.apple.dt.Xcode"
        | "com.mitchellh.ghostty" => Some("verbatim"),
        _ => None,
    }
}

#[tauri::command]
pub fn island_panel(
    window: WebviewWindow,
    regions: Vec<crate::response_input::HitRect>,
) -> Result<(), String> {
    if window.label() != "companion" || regions.len() > 3 || !regions.iter().all(|r| r.valid()) {
        return Err("Invalid island geometry".into());
    }
    let app = window.app_handle();
    *app.state::<crate::response_input::InputRegions>()
        .companion
        .lock()
        .unwrap() = regions;
    crate::overlay::activity_lens(app);
    crate::overlay::refresh_response_input(app);
    Ok(())
}

fn cards(app: &AppHandle) -> Vec<Value> {
    use rusqlite::{Connection, OpenFlags};
    let mut items = vec![];
    if let Some(task)=crate::live::task::card(app){items.push(task);}
    let readonly = |path| Connection::open_with_flags(path, OpenFlags::SQLITE_OPEN_READ_ONLY).ok();
    if let Some(db) = app.path().home_dir().ok().and_then(|home| {
        readonly(home.join("Library/Application Support/Whisperpunk/Search/files.sqlite3"))
    }) {
        if let Ok((name, result, date)) = db.query_row(
            "SELECT workflow,result,finished FROM workflow_runs ORDER BY id DESC LIMIT 1",
            [],
            |r| {
                Ok((
                    r.get::<_, String>(0)?,
                    r.get::<_, String>(1)?,
                    r.get::<_, f64>(2)?,
                ))
            },
        ) {
            items.push(json!({"title":name,"detail":result,"date":date,"open":"workflows"}));
        }
    }
    if let Some(db) = readonly(
        app.state::<crate::RuntimeDirectory>()
            .0
            .join("Training/jobs.sqlite3"),
    ) {
        if let Ok((state, step, total)) = db.query_row(
            "SELECT state,step,steps FROM jobs ORDER BY id DESC LIMIT 1",
            [],
            |r| {
                Ok((
                    r.get::<_, String>(0)?,
                    r.get::<_, i64>(1)?,
                    r.get::<_, i64>(2)?,
                ))
            },
        ) {
            items.push(json!({"title":"Training","detail":format!("{state} · {step}/{total}"),"open":"train"}));
        }
    }
    let mut agents = std::collections::BTreeSet::new();
    for app in objc2_app_kit::NSWorkspace::sharedWorkspace()
        .runningApplications()
        .iter()
    {
        if let Some(name) = app.localizedName().map(|s| s.to_string()) {
            match name.as_str() {
                "Codex" | "Claude" | "Cursor" | "Unsloth" => {
                    agents.insert(name);
                }
                "Music" | "Spotify" => {
                    items.push(json!({"title":name,"detail":"Open player","open":name}))
                }
                _ => {}
            }
        }
    }
    if !agents.is_empty() {
        items.push(json!({"title":"Agent apps open","detail":agents.into_iter().collect::<Vec<_>>().join(" · ")}));
    }
    if let Ok(calendar) = crate::mac_actions::launcher_calendar(String::new(), false) {
        let next = &calendar["rows"][0];
        if !next.is_null() {
            items.insert(
                0,
                json!({"title":next["name"],"detail":next["preview"],"open":"Calendar"}),
            );
        }
    }
    items
}

#[tauri::command]
pub async fn island_cards(
    window: WebviewWindow,
    open: Option<String>,
) -> Result<Vec<Value>, String> {
    if window.label() != "companion" {
        return Err("Island only".into());
    }
    let app = window.app_handle().clone();
    if let Some(action) = open {
        match action.as_str() {
            "workflows" => crate::launcher::show_workflows(&app)?,
            "train" => crate::training::show(&app)?,
            "timers" => crate::launcher::open_query(&app, "timers".into()),
            "weather-source" => {
                std::process::Command::new("/usr/bin/open")
                    .arg("https://open-meteo.com/")
                    .spawn().map_err(|e| e.to_string())?;
            }
            "Calendar" | "Music" | "Spotify" => {
                std::process::Command::new("/usr/bin/open")
                    .args(["-a", &action])
                    .spawn()
                    .map_err(|e| e.to_string())?;
            }
            _ => return Err("Unknown island destination".into()),
        }
        return Ok(vec![]);
    }
    let mut items = tauri::async_runtime::spawn_blocking(move || cards(&app))
        .await
        .map_err(|e| e.to_string())?;
    if let Ok(ids) = crate::notifications::timers().await {
        if let Some(deadline) = ids
            .iter()
            .filter_map(|id| id.split('.').nth(1)?.parse::<u64>().ok())
            .min()
        {
            items.insert(
                0,
                json!({"title":"Timer","deadline":deadline,"open":"timers"}),
            );
        }
    }
    Ok(items)
}
