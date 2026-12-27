//! Local Punk Bar commands. The same identifiers drive search, actions and global bindings.
use crate::{AppState, Control, RuntimeDirectory, Settings};
use handy_keys::{Hotkey, HotkeyId, HotkeyManager, Modifiers};
use serde_json::{json, Value};
use std::{
    collections::{BTreeMap, HashMap},
    sync::{LazyLock, Mutex},
};
use tauri::{AppHandle, Manager, WebviewWindow};

type Bindings = BTreeMap<String, String>;
pub type Registered = HashMap<HotkeyId, String>;
static PANES: LazyLock<Vec<[String; 3]>> = LazyLock::new(|| {
    serde_json::from_str(include_str!("../../web/settings-panes.json"))
        .expect("settings pane catalog")
});
static TOOLS: LazyLock<Vec<Value>> = LazyLock::new(|| {
    serde_json::from_str(include_str!("../../scripts/punkbar-tools.json"))
        .expect("Punk Bar tool catalog")
});
const LAYOUTS: [&str; 4] = ["left", "right", "center", "maximize"];
const WIDGETS: [&str; 14] = [
    "ui",
    "engine",
    "workflows",
    "live-workflows",
    "harness",
    "widgets",
    "island",
    "builder",
    "orders",
    "models",
    "train",
    "projects",
    "shortcuts",
    "settings",
];
#[derive(Default)]
pub struct Desktop {
    bindings: Mutex<Bindings>,
    pub target: std::sync::atomic::AtomicI32,
    pub last: std::sync::Arc<Mutex<String>>,
}
impl Desktop {
    pub fn load(dir: &std::path::Path) -> Result<Self, String> {
        let path = dir.join("command-hotkeys.json");
        let bindings = match std::fs::read(path) {
            Ok(data) => serde_json::from_slice(&data)
                .map_err(|e| format!("Invalid command hotkeys: {e}"))?,
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => Bindings::new(),
            Err(e) => return Err(e.to_string()),
        };
        Ok(Self {
            bindings: Mutex::new(bindings),
            ..Default::default()
        })
    }
}
fn parts(id: &str) -> Result<(&str, &str), String> {
    let (kind, arg) = id.split_once(':').ok_or("Unknown command")?;
    let ok = match kind {
        "pane" => PANES.iter().any(|p| p[1] == arg),
        "layout" => LAYOUTS.contains(&arg),
        "widget" => WIDGETS.contains(&arg),
        "timer" => arg
            .parse::<u32>()
            .is_ok_and(|n| (1..=604800).contains(&n) && n.to_string() == arg),
        "tool" => TOOLS.iter().any(|t| t["id"] == arg),
        "dictation" => matches!(arg, "copy" | "paste"),
        _ => false,
    };
    ok.then_some((kind, arg))
        .ok_or("Unknown command or invalid timer duration".into())
}
fn chord(value: &str) -> Result<Hotkey, String> {
    let key: Hotkey = value
        .parse()
        .map_err(|e: handy_keys::Error| e.to_string())?;
    if key.key.is_none()
        || !key
            .modifiers
            .intersects(Modifiers::CMD | Modifiers::OPT | Modifiers::CTRL)
    {
        return Err("Include Command, Option or Control and a key.".into());
    }
    Ok(key)
}
fn overlaps(a: Hotkey, b: Hotkey) -> bool {
    a.key == b.key && (a.modifiers.matches(b.modifiers) || b.modifiers.matches(a.modifiers))
}
fn reserved(key: Hotkey, s: &Settings) -> bool {
    let mut keys = vec![
        s.shortcut.as_str(),
        crate::launcher::shortcut(&s.shortcut),
        crate::chat::TOGGLE_SHORTCUT,
        s.new_chat_shortcut(),
        s.available_chord(
            crate::chat::profiles::SHORTCUT,
            crate::chat::profiles::ALTERNATE,
        ),
    ];
    keys.extend(
        s.capture_shortcuts()
            .entries()
            .into_iter()
            .map(|(key, _, _)| key),
    );
    keys.into_iter()
        .filter_map(|k| k.parse().ok())
        .any(|k| overlaps(key, k))
}
pub fn check_settings(app: &AppHandle, s: &Settings) -> Result<(), String> {
    if app
        .state::<Desktop>()
        .bindings
        .lock()
        .unwrap()
        .values()
        .filter_map(|v| chord(v).ok())
        .any(|k| reserved(k, s))
    {
        Err(
            "That shortcut conflicts with a Punk Bar command. Change its hotkey in Punk Bar first."
                .into(),
        )
    } else {
        Ok(())
    }
}
pub fn register(app: &AppHandle, manager: &HotkeyManager, s: &Settings) -> Registered {
    let mut live = Registered::new();
    for (id, value) in app.state::<Desktop>().bindings.lock().unwrap().iter() {
        if let Ok(k) = chord(value) {
            if parts(id).is_ok() && !reserved(k, s) {
                if let Ok(n) = manager.register(k) {
                    live.insert(n, id.clone());
                    continue;
                }
            }
        }
        crate::diagnostic(app, &format!("Command hotkey unavailable for {id}"));
    }
    live
}
pub fn bind(
    app: &AppHandle,
    id: String,
    value: String,
    s: &Settings,
    hook: Option<&mut crate::ScreenshotShortcuts>,
) -> Result<(), String> {
    parts(&id)?;
    let state = app.state::<Desktop>();
    let mut stored = state.bindings.lock().unwrap();
    let mut next = stored.clone();
    let mut added = None;
    let hook =
        hook.ok_or("Global shortcuts are unavailable. Enable Accessibility and try again.")?;
    if value.is_empty() {
        next.remove(&id);
    } else {
        let k = chord(&value)?;
        if reserved(k, s)
            || next
                .iter()
                .any(|(other, v)| other != &id && chord(v).is_ok_and(|old| overlaps(k, old)))
        {
            return Err("This shortcut already belongs to another Selflayer command.".into());
        }
        if stored.get(&id).and_then(|v| chord(v).ok()) == Some(k) {
            return Ok(());
        }
        added = Some(hook.manager.register(k).map_err(|e| e.to_string())?);
        next.insert(id.clone(), k.to_handy_string());
    }
    let path = app
        .state::<RuntimeDirectory>()
        .0
        .join("command-hotkeys.json");
    let save = (|| -> std::io::Result<()> {
        let file = tempfile::NamedTempFile::new_in(path.parent().unwrap())?;
        serde_json::to_writer_pretty(file.as_file(), &next)?;
        file.as_file().sync_all()?;
        file.persist(&path)?;
        Ok(())
    })();
    if let Err(e) = save {
        if let Some(k) = added {
            let _ = hook.manager.unregister(k);
        }
        return Err(e.to_string());
    }
    hook.commands.retain(|k, v| {
        if v == &id {
            let _ = hook.manager.unregister(*k);
            false
        } else {
            true
        }
    });
    if let Some(k) = added {
        hook.commands.insert(k, id);
    }
    *stored = next;
    Ok(())
}
fn check(w: &WebviewWindow) -> Result<(), String> {
    if w.label() == "launcher" {
        Ok(())
    } else {
        Err("Open Punk Bar to use this command.".into())
    }
}
#[tauri::command]
pub fn desktop_catalog(window: WebviewWindow) -> Result<Value, String> {
    check(&window)?;
    let state = window.state::<Desktop>();
    Ok(json!({"panes":*PANES,"bindings":state.bindings.lock().unwrap().clone()}))
}
#[tauri::command]
pub async fn desktop_bind(window: WebviewWindow, id: String, chord: String) -> Result<(), String> {
    check(&window)?;
    let (tx, rx) = tokio::sync::oneshot::channel();
    window
        .state::<AppState>()
        .tx
        .send(Control::BindCommand(id, chord, tx))
        .map_err(|e| e.to_string())?;
    rx.await.map_err(|e| e.to_string())?
}
pub fn front_pid() -> i32 {
    #[cfg(target_os = "macos")]
    {
        objc2_app_kit::NSWorkspace::sharedWorkspace()
            .frontmostApplication()
            .map_or(0, |a| a.processIdentifier())
    }
    #[cfg(not(target_os = "macos"))]
    {
        0
    }
}
#[tauri::command]
pub async fn desktop_run(window: WebviewWindow, id: String) -> Result<String, String> {
    check(&window)?;
    let app = window.app_handle().clone();
    let pid = app
        .state::<Desktop>()
        .target
        .load(std::sync::atomic::Ordering::SeqCst);
    let result = run(&app, &id, pid).await;
    #[cfg(target_os = "macos")]
    if id == "dictation:paste" && !window.is_visible().unwrap_or(false) {
        let feedback = match &result {
            Ok(message) if message == "Pasted" => None,
            Ok(message) | Err(message) => Some(message.clone()),
        };
        if let Some(body) = feedback {
            let _ = crate::notifications::post(crate::notifications::Notice {
                identifier: "punk.dictation.recovery".into(),
                group: "commands",
                title: "Paste here",
                body,
            })
            .await;
        }
    }
    let msg = result?;
    if id.starts_with("layout:") || id.starts_with("pane:") {
        crate::launcher::dismiss(&window)?;
    }
    Ok(msg)
}
pub fn fire(app: &AppHandle, id: String) {
    let pid = front_pid();
    let app = app.clone();
    tauri::async_runtime::spawn(async move {
        if let Err(e) = run(&app, &id, pid).await {
            crate::diagnostic(&app, &format!("Punk Bar command failed: {e}"));
            #[cfg(target_os = "macos")]
            let _ = crate::notifications::post(crate::notifications::Notice {
                identifier: "punk.command.error".into(),
                group: "commands",
                title: "Punk Bar",
                body: e,
            })
            .await;
        }
    });
}
async fn run(app: &AppHandle, id: &str, pid: i32) -> Result<String, String> {
    let (kind, arg) = parts(id)?;
    #[cfg(target_os = "macos")]
    match kind {
        "tool" => {
            let prefix = TOOLS
                .iter()
                .find(|t| t["id"] == arg)
                .and_then(|t| t["prefix"].as_str())
                .ok_or("Unknown tool")?;
            crate::launcher::open_query(app, format!("{prefix} "));
            return Ok("Enter the command argument".into());
        }
        "widget" => {
            crate::launcher::launcher_open_widget(
                app.get_webview_window("launcher")
                    .ok_or("Punk Bar unavailable")?,
                arg.to_owned(),
                None,
            )?;
            return Ok("Opened widget".into());
        }
        "pane" => {
            let url = format!("x-apple.systempreferences:{arg}");
            return tauri::async_runtime::spawn_blocking(move || {
                std::process::Command::new("/usr/bin/open")
                    .arg(url)
                    .status()
                    .map_err(|e| e.to_string())?
                    .success()
                    .then(|| "Opened System Settings".into())
                    .ok_or("Could not open System Settings".into())
            })
            .await
            .map_err(|e| e.to_string())?;
        }
        "layout" => {
            let layout = arg.to_owned();
            tauri::async_runtime::spawn_blocking(move || {
                crate::mac_actions::layout_window(&layout, pid)
            })
            .await
            .map_err(|e| e.to_string())??;
            return Ok("Window arranged".into());
        }
        "timer" => {
            let seconds = arg.parse::<u32>().unwrap();
            let allowed = crate::notifications::schedule(
                crate::notifications::Notice {
                    identifier: "punk-timer".into(),
                    group: "timers",
                    title: "Timer finished",
                    body: format!("Your {} timer is up.", duration(seconds)),
                },
                Some(seconds),
            )
            .await?;
            return if allowed {
                Ok(format!("Started {} timer", duration(seconds)))
            } else {
                Err("Allow Selflayer notifications in System Settings to start a timer.".into())
            };
        }
        "dictation" => {
            let text = app.state::<Desktop>().last.lock().unwrap().clone();
            if text.is_empty() {
                return Err("No completed dictation since Selflayer started.".into());
            }
            if arg == "copy" {
                tauri::async_runtime::spawn_blocking(move || {
                    crate::mac_actions::copy_transcript(text)
                })
                .await
                .map_err(|e| e.to_string())??;
                return Ok("Copied last dictation".into());
            }
            if front_pid() != pid || pid <= 0 {
                return Err("Open Punk Bar over the intended text field.".into());
            }
            if let Some(w) = app.get_webview_window("launcher") {
                if w.is_visible().unwrap_or(false) {
                    crate::launcher::dismiss(&w)?;
                }
            }
            let active = std::sync::Arc::new(std::sync::atomic::AtomicU64::new(0));
            let target = crate::mac_actions::dictation_context(0, active.clone());
            return tauri::async_runtime::spawn_blocking(move || {
                let field = target
                    .recv_timeout(std::time::Duration::from_secs(6))
                    .map_err(|_| "Destination timed out")??;
                if field["pid"].as_i64() != Some(pid.into()) {
                    return Err("The target application changed.".into());
                }
                crate::mac_actions::deliver(&text, &Ok(field), 0, &active)
            })
            .await
            .map_err(|e| e.to_string())?;
        }
        _ => (),
    }
    Err("This command requires macOS.".into())
}
fn duration(n: u32) -> String {
    if n % 3600 == 0 {
        format!("{}h", n / 3600)
    } else if n % 60 == 0 {
        format!("{}m", n / 60)
    } else {
        format!("{n}s")
    }
}
#[tauri::command]
pub async fn desktop_timers(
    window: WebviewWindow,
    cancel: Option<String>,
) -> Result<Vec<String>, String> {
    check(&window)?;
    #[cfg(target_os = "macos")]
    {
        let mut ids = crate::notifications::timers().await?;
        if let Some(id) = cancel {
            if !ids.contains(&id) {
                return Err("That timer already finished.".into());
            }
            crate::notifications::cancel_timer(&id);
            ids.retain(|v| v != &id);
        }
        return Ok(ids);
    }
    #[cfg(not(target_os = "macos"))]
    Err("Timers require macOS.".into())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn commands_validate_before_dispatch_and_registration() {
        for id in [
            "pane:com.apple.Sound-Settings.extension",
            "layout:right",
            "widget:harness",
            "timer:1",
            "timer:604800",
            "dictation:copy",
            "dictation:paste",
            "tool:convert",
        ] {
            assert!(parts(id).is_ok(), "{id}");
        }
        for id in [
            "timer:0",
            "timer:01",
            "timer:604801",
            "pane:file:///tmp",
            "layout:other",
            "widget:actions",
            "dictation:save",
            "tool:shell",
        ] {
            assert!(parts(id).is_err(), "{id}");
        }
    }
    #[test]
    fn bindings_require_a_chord_and_preserve_builtin_shortcuts() {
        let settings = Settings::default();
        assert!(chord("j").is_err());
        assert!(chord("cmd").is_err());
        assert!(reserved(
            chord(crate::launcher::shortcut(&settings.shortcut)).unwrap(),
            &settings
        ));
        assert!(!reserved(chord("ctrl+option+j").unwrap(), &settings));
        assert!(overlaps(
            chord("ctrl+option+j").unwrap(),
            chord("option+ctrl+j").unwrap()
        ));
    }
}
