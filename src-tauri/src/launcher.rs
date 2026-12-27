use crate::chat;
use handy_keys::Hotkey;
use serde_json::{json, Value};
use std::{
    collections::HashMap,
    io::{BufRead, BufReader, Write},
    path::PathBuf,
    process::{Child, ChildStdin, Command, Stdio},
    sync::{
        atomic::{AtomicU64, Ordering},
        Arc, Mutex,
    },
    time::Duration,
};
use tauri::{AppHandle, Emitter, Manager, WebviewWindow};
use tokio::sync::oneshot;

pub fn shortcut(dictation: &str) -> &'static str {
    let standard: Hotkey = "cmd+space".parse().expect("launcher shortcut");
    if dictation
        .parse::<Hotkey>()
        .is_ok_and(|k| k.key == standard.key && standard.modifiers.matches(k.modifiers))
    {
        "alt+cmd+space"
    } else {
        "cmd+space"
    }
}

type Pending = Arc<Mutex<HashMap<u64, oneshot::Sender<Result<Value, String>>>>>;

#[cfg(target_os = "macos")]
#[derive(serde::Deserialize)]
#[serde(tag = "kind", rename_all = "snake_case")]
enum IndexNotice {
    Finished { count: u64, failed: u64 },
    ImportantMail { count: u64, detail: String },
    Workflow { detail: String },
}

#[cfg(target_os = "macos")]
impl IndexNotice {
    fn notification(&self, id: u64) -> crate::notifications::Notice {
        let files = |n: u64| format!("{n} {}", if n == 1 { "file" } else { "files" });
        let (title, body) = match *self {
            Self::Finished { count, failed } => {
                let mut summary = format!("{} indexed.", files(count));
                if failed > 0 {
                    summary.push_str(&format!(" {failed} unreadable."));
                }
                ("Indexing finished", summary)
            }
            Self::Workflow {ref detail} => ("Selflayer workflow",detail.clone()),
            Self::ImportantMail { count, ref detail } => ("Important mail", if count > 1 {
                format!("{detail} (+{} more)", count - 1)
            } else { detail.clone() }),
        };
        crate::notifications::Notice {
            identifier: format!("search.{id}"),
            group: if matches!(self, Self::ImportantMail { .. }) { "mail" } else { "search" },
            title,
            body,
        }
    }
}

#[cfg(target_os = "macos")]
fn deliver_notice(app: &AppHandle, in_flight: &Arc<AtomicU64>, message: Value) {
    let Some(id) = message["id"].as_u64().filter(|id| *id > 0) else {
        return;
    };
    let Ok(event) = serde_json::from_value::<IndexNotice>(message) else {
        return;
    };
    if in_flight.swap(id, Ordering::SeqCst) == id {
        return;
    }
    let in_flight = in_flight.clone();
    let app = app.clone();
    tauri::async_runtime::spawn(async move {
        let notice = event.notification(id);
        let title = notice.title;
        match crate::notifications::post(notice).await {
            Ok(accepted) => {
                crate::diagnostic(
                    &app,
                    &format!(
                        "Notification {id} {title}: {}",
                        if accepted {
                            "accepted by macOS"
                        } else {
                            "disabled in macOS"
                        }
                    ),
                );
                let _ = app
                    .state::<Service>()
                    .request(&app, json!({"op":"notice_ack","notice":id,"outcome":if accepted {"accepted"} else {"disabled"}}))
                    .await;
            }
            Err(e) => crate::diagnostic(&app, &format!("Notification {id} {title} deferred: {e}")),
        }
        let _ = in_flight.compare_exchange(id, 0, Ordering::SeqCst, Ordering::SeqCst);
    });
}
struct Client {
    child: Child,
    input: ChildStdin,
    pending: Pending,
}
impl Drop for Client {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}
#[derive(Default)]
pub struct Service {
    client: Mutex<Option<Client>>,
    preview: Option<PathBuf>,
    widget_request: Mutex<Option<Value>>,
    #[cfg(target_os = "macos")]
    apps: Mutex<Vec<Value>>,
    serial: AtomicU64,
    activity: AtomicU64,
    presentation: AtomicU64,
}
impl Service {
    /// Preview windows can exercise real search against a disposable index and folder.
    pub fn preview(directory: PathBuf) -> Self {
        Self { preview: Some(directory), ..Default::default() }
    }
    #[cfg(target_os = "macos")]
    fn app_target(&self, bundle_id: &str) -> Result<Value, String> {
        self.apps
            .lock()
            .unwrap()
            .iter()
            .find(|app| app["bundle_id"].as_str() == Some(bundle_id))
            .cloned()
            .ok_or_else(|| "This application is no longer in the launcher".into())
    }

    fn start(&self, app: &AppHandle) -> Result<Client, String> {
        let root = app
            .path()
            .home_dir()
            .map_err(|e| e.to_string())?
            .join("Library/Application Support/Whisperpunk/Search");
        let executable = root.join("venv/bin/python");
        let bundled = app
            .path()
            .resource_dir()
            .map_err(|e| e.to_string())?
            .join("setup/launcher_worker.py");
        #[cfg(debug_assertions)]
        let bundled = if bundled.is_file() {
            bundled
        } else {
            PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../scripts/launcher_worker.py")
        };
        let python = if executable.is_file() {
            executable
        } else {
            PathBuf::from("/usr/bin/python3")
        };
        // Bytecode caches would modify the signed application on first import.
        let mut command = Command::new(python);
        command.args(["-E", "-s", "-B", "-u"]).arg(bundled);
        if let Some(directory) = &self.preview {
            let files = directory.join("Files");
            std::fs::create_dir_all(&files).map_err(|e| e.to_string())?;
            command.arg(directory.join("Search")).arg(files);
        }
        let mut child = command
            .env("WHISPERPUNK_HARNESS_DIR",app.state::<crate::RuntimeDirectory>().0.join("Harness"))
            .env("WHISPERPUNK_ENGINE_SOCKET", app.state::<crate::RuntimeDirectory>().0.join("EngineBridge/quick.sock"))
            .env("HF_HUB_OFFLINE", "1")
            .env("TOKENIZERS_PARALLELISM", "false")
            .env("HF_HUB_DISABLE_PROGRESS_BARS", "1")
            .env("PYTORCH_ENABLE_MPS_FALLBACK", "1")
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .map_err(|e| format!("Could not start file search: {e}"))?;
        let errors = child.stderr.take().unwrap();
        let handle = app.clone();
        std::thread::spawn(move || {
            for line in BufReader::new(errors).lines().map_while(Result::ok) {
                if line.starts_with("Launcher: ") {
                    crate::diagnostic(&handle, &line);
                }
            }
        });
        let input = child.stdin.take().unwrap();
        let output = child.stdout.take().unwrap();
        let pending: Pending = Arc::default();
        let replies = pending.clone();
        #[cfg(target_os = "macos")]
        let owner = app.clone();
        std::thread::spawn(move || {
            #[cfg(target_os = "macos")]
            let in_flight = Arc::new(AtomicU64::new(0));
            for line in BufReader::new(output).lines().map_while(Result::ok) {
                let Ok(mut reply) = serde_json::from_str::<Value>(&line) else {
                    continue;
                };
                #[cfg(target_os = "macos")]
                if let Some(notice) = reply.get_mut("notice") {
                    deliver_notice(&owner, &in_flight, notice.take());
                    continue;
                }
                let Some(id) = reply["id"].as_u64() else {
                    continue;
                };
                if let Some(sender) = replies.lock().unwrap().remove(&id) {
                    let _ = sender.send(match reply["error"].as_str() {
                        Some(message) => Err(message.into()),
                        None => Ok(reply["value"].take()),
                    });
                }
            }
            replies.lock().unwrap().clear();
        });
        Ok(Client {
            child,
            input,
            pending,
        })
    }
    pub(crate) async fn request(&self, app: &AppHandle, mut request: Value) -> Result<Value, String> {
        let id = self.serial.fetch_add(1, Ordering::Relaxed);
        request["id"] = json!(id);
        let (sender, receiver) = oneshot::channel();
        let pending = {
            let mut guard = self.client.lock().unwrap();
            if guard
                .as_mut()
                .is_none_or(|c| !matches!(c.child.try_wait(), Ok(None)))
            {
                *guard = Some(self.start(app)?);
            }
            let c = guard.as_mut().unwrap();
            c.pending.lock().unwrap().insert(id, sender);
            if writeln!(c.input, "{request}").is_err() {
                *guard = None;
                return Err("File search restarted. Try again.".into());
            }
            c.pending.clone()
        };
        let result = tokio::time::timeout(Duration::from_secs(25), receiver).await;
        pending.lock().unwrap().remove(&id);
        result
            .map_err(|_| "File search timed out")?
            .map_err(|_| "File search stopped")?
    }
}

pub fn set_busy(app: &AppHandle, busy: bool) {
    if !cfg!(target_os = "macos") || app.try_state::<Service>().is_none() {
        return;
    }
    let version = app
        .state::<Service>()
        .activity
        .fetch_add(1, Ordering::Relaxed);
    let app = app.clone();
    tauri::async_runtime::spawn(async move {
        let _ = app
            .state::<Service>()
            .request(&app, json!({"op":"pause","busy":busy,"version":version}))
            .await;
    });
}
fn check(window: &WebviewWindow) -> Result<(), String> {
    if window.label() == "launcher" {
        Ok(())
    } else {
        Err("This action belongs to the file launcher".into())
    }
}

pub fn tab_query(question: &str) -> Option<String> {
    let lower = question.trim().to_lowercase();
    ["/tabs", "look at my open tabs", "look at my tabs", "search my open tabs", "search my tabs",
     "найди в моих вкладках", "посмотри в моих вкладках"].into_iter().find_map(|prefix| {
        let rest = lower.strip_prefix(prefix)?;
        if !rest.starts_with(|c:char| c.is_whitespace() || ",:;–—".contains(c)) { return None; }
        let query = rest.trim_start_matches(|c:char| c.is_whitespace() || ",:;–—".contains(c));
        let query = query.strip_prefix("for ").unwrap_or(query).trim();
        (!query.is_empty()).then(|| query.to_string())
    })
}

pub async fn tab_sources(app: &AppHandle, query: String) -> Result<Vec<crate::conversations::Document>, String> {
    let result = app.state::<Service>().request(app, json!({"op":"tab_question","query":query})).await?;
    serde_json::from_value(result).map_err(|_| "Could not read matching open tabs.".into())
}
pub fn toggle(app: &AppHandle) {
    present(app, true, None);
}
pub fn open(app: &AppHandle) { present(app, false, None); }
pub fn open_query(app: &AppHandle, query: String) { present(app, false, Some(query)); }
fn present(app: &AppHandle, toggle: bool, query: Option<String>) {
    let app = app.clone();
    let handle = app.clone();
    let _ = handle.run_on_main_thread(move || {
        let Some(w) = app.get_webview_window("launcher") else {
            return;
        };
        if toggle && w.is_visible().unwrap_or(false) {
            let _ = dismiss(&w);
            return;
        }
        app.state::<crate::desktop::Desktop>().target.store(crate::desktop::front_pid(),Ordering::SeqCst);
        if let Err(error) = layout(&w, 172, true) {
            crate::diagnostic(&app, &format!("Launcher layout failed: {error}"));
        }
        #[cfg(target_os = "macos")]
        {
            use tauri_nspanel::ManagerExt;
            let Ok(panel) = app.get_webview_panel("launcher") else {
                return;
            };
            panel.order_front_regardless();
            // Accept typing without activating Selflayer or switching the front app's Space.
            panel.make_key_and_order_front();
            crate::overlay::launcher_lens(&app);
        }
        #[cfg(not(target_os = "macos"))]
        if w.show().and_then(|_| w.set_focus()).is_err() {
            return;
        }
        let _ = w.emit("launcher-open", query);
        crate::diagnostic(&app, "Launcher shown");
    });
}
pub fn dismiss(w: &WebviewWindow) -> Result<(), String> {
    if let Some(service) = w.app_handle().try_state::<Service>() {
        service.presentation.fetch_add(1, Ordering::SeqCst);
    }
    let _ = w.emit("launcher-closed", ());
    w.hide().map_err(|e| e.to_string())?;
    #[cfg(target_os = "macos")]
    crate::overlay::launcher_lens(w.app_handle());
    Ok(())
}
fn vertical_frame(work_height: f64, requested: u16) -> (f64, f64) {
    const BAR: u16 = 68;
    // Anchor the input itself. Additional results scroll below it without moving the caret.
    let top = (work_height * 0.46 - f64::from(BAR) / 2.).max(0.);
    let available = (work_height - top - 16.).max(f64::from(BAR));
    (top, f64::from(requested.clamp(BAR, 706)).min(available))
}
fn layout(w: &WebviewWindow, height: u16, opening: bool) -> Result<(), String> {
    let app = w.app_handle();
    // Take the pointer's display at invocation. Keep that display as the list grows.
    let pointer_monitor = || {
        app.cursor_position()
            .ok()
            .and_then(|p| app.monitor_from_point(p.x, p.y).ok().flatten())
    };
    let monitor = if opening {
        pointer_monitor().or_else(|| w.current_monitor().ok().flatten())
    } else {
        w.current_monitor().ok().flatten().or_else(pointer_monitor)
    }
    .ok_or("No display available")?;
    let scale = monitor.scale_factor();
    let area = monitor.work_area();
    let width = (area.size.width as f64 / scale - 24.).clamp(220., 700.);
    let (top, height) = vertical_frame(area.size.height as f64 / scale, height);
    let size = tauri::LogicalSize::new(width, height);
    let pos = tauri::PhysicalPosition::new(
        area.position.x + ((area.size.width as f64 - width * scale) / 2.) as i32,
        area.position.y + (top * scale) as i32,
    );
    w.set_size(size)
        .and_then(|_| w.set_position(pos))
        .map_err(|e| e.to_string())
}

#[tauri::command]
pub fn launcher_layout(window: WebviewWindow, height: u16) -> Result<(), String> {
    check(&window)?;
    layout(&window, height, false)
}
#[tauri::command]
pub fn launcher_hide(window: WebviewWindow) -> Result<(), String> {
    check(&window)?;
    dismiss(&window)
}
#[tauri::command]
pub fn widget_request(window: WebviewWindow) -> Result<Option<Value>, String> {
    if window.label() != "widgets" { return Err("Widgets only".into()); }
    Ok(window.state::<Service>().widget_request.lock().unwrap().take())
}

#[tauri::command]
pub async fn widget_plan(window: WebviewWindow, request: String, previous: Option<Value>) -> Result<Value, String> {
    if window.label() != "widgets" || request.trim().is_empty() || request.chars().count() > 500
        || previous.as_ref().is_some_and(|p| p.to_string().len() > 1024) {
        return Err("Describe a widget in up to 500 characters.".into());
    }
    tauri::async_runtime::spawn_blocking(move || {
        let mut worker = crate::engine::studio_process("widget")?;
        worker.request(json!({"request":request,"previous":previous}), 0, &AtomicU64::new(0), Duration::from_secs(120))
    }).await.map_err(|_| "Couldn’t start the widget designer.".to_owned())?
}

#[tauri::command]
pub fn launcher_open_widget(window: WebviewWindow, id: String, draft: Option<Value>) -> Result<(), String> {
    let allowed = match window.label() {
        "launcher" => matches!(id.as_str(),"widgets"|"orders"|"island"|"builder"|"ui"|"engine"|"harness"|"models"|"train"|"workflows"|"live-workflows"|"projects"|"shortcuts"|"settings"),
        "harness" => matches!(id.as_str(),"projects"|"workflows"|"actions"),
        "companion" => id == "island",
        "workflows" => id == "orders",
        "widgets" => id == "live-workflows",
        "settings" => matches!(id.as_str(), "orders"|"workflows"|"live-workflows"|"harness"|"engine"),
        "models" => id == "preferences",
        _ => false,
    };
    if !allowed { return Err("Unknown widget destination.".into()); }
    let app=window.app_handle();
    if window.label()=="launcher" { dismiss(&window)?; }
    match id.as_str() {
        "engine"|"models"=>crate::models::show(app),
        "train"=>crate::training::show(app),
        "widgets"|"orders"|"island"|"builder"=>{
            // Hand off the prompt once, without putting it in a URL or local storage.
            if id=="builder" {
                *app.state::<Service>().widget_request.lock().unwrap()=draft;
            }
            let window=match app.get_webview_window("widgets"){
                Some(w)=>{w.emit("widgets-focus",&id).map_err(|e|e.to_string())?;w},
                None=>tauri::WebviewWindowBuilder::new(app,"widgets",tauri::WebviewUrl::App(format!("widgets.html?view={id}").into()))
                    .title("Selflayer Widgets").inner_size(900.,720.).min_inner_size(400.,360.)
                    .prevent_overflow_with_margin(tauri::LogicalSize::new(24.,52.)).center().build().map_err(|e|e.to_string())?,
            };
            window.show().and_then(|()|window.set_focus()).map_err(|e|e.to_string())
        },
        "workflows"=>show_workflows(app),
        "live-workflows"=>show_workflows_at(app, Some("live")),
        "harness"=>crate::chat::workbench::show(app),
        "projects"=>crate::projects::show(app),
        "actions"=>crate::chat::show_settings(app,Some(crate::finish::HelpPage::Commands)),
        "ui"=>crate::chat::show_settings(app,Some(crate::finish::HelpPage::Guide)),
        "settings"|"preferences"=>crate::chat::show_settings(app,None),
        "shortcuts"=>crate::chat::show_settings(app,Some(crate::finish::HelpPage::Shortcuts)),
        _=>Err("Unknown widget destination.".into()),
    }
}
#[tauri::command]
pub async fn launcher_apps(window: WebviewWindow) -> Result<Vec<Value>, String> {
    if window.label() != "workflows" { check(&window)?; }
    #[cfg(target_os = "macos")]
    {
        let apps = tauri::async_runtime::spawn_blocking(crate::mac_actions::installed_apps)
            .await
            .map_err(|e| e.to_string())??;
        window
            .state::<Service>()
            .apps
            .lock()
            .unwrap()
            .clone_from(&apps);
        Ok(apps)
    }
    #[cfg(not(target_os = "macos"))]
    Ok(Vec::new())
}

#[tauri::command]
pub async fn launcher_open_app(
    window: WebviewWindow,
    bundle_id: String,
    reveal: bool,
) -> Result<(), String> {
    check(&window)?;
    #[cfg(target_os = "macos")]
    {
        let target = window.state::<Service>().app_target(&bundle_id)?;
        tauri::async_runtime::spawn_blocking(move || {
            crate::mac_actions::open_launcher_app(target, reveal)
        })
        .await
        .map_err(|e| e.to_string())?
    }
    #[cfg(not(target_os = "macos"))]
    {
        let _ = (bundle_id, reveal);
        Err("Application search requires macOS".into())
    }
}

#[tauri::command]
pub async fn launcher_app_icon(window: WebviewWindow, bundle_id: String) -> Result<String, String> {
    check(&window)?;
    #[cfg(target_os = "macos")]
    {
        let target = window.state::<Service>().app_target(&bundle_id)?;
        tauri::async_runtime::spawn_blocking(move || crate::mac_actions::launcher_app_icon(target))
            .await
            .map_err(|e| e.to_string())?
    }
    #[cfg(not(target_os = "macos"))]
    {
        let _ = bundle_id;
        Err("Application icons require macOS".into())
    }
}

#[tauri::command]
pub async fn launcher_contacts(window: WebviewWindow, query: String, authorize: bool) -> Result<Value, String> {
    check(&window)?;
    #[cfg(target_os = "macos")]
    {
        tauri::async_runtime::spawn_blocking(move || crate::mac_actions::launcher_contacts(query, authorize))
            .await.map_err(|e| e.to_string())?
    }
    #[cfg(not(target_os = "macos"))]
    {
        let _ = (query, authorize);
        Ok(json!({"access":"unavailable","contacts":[]}))
    }
}

#[tauri::command]
pub async fn launcher_open_contact(window: WebviewWindow, id: String) -> Result<(), String> {
    check(&window)?;
    #[cfg(target_os = "macos")]
    {
        tauri::async_runtime::spawn_blocking(move || crate::mac_actions::open_launcher_contact(id))
            .await.map_err(|e| e.to_string())?
    }
    #[cfg(not(target_os = "macos"))]
    {
        let _ = id;
        Err("Contacts require macOS".into())
    }
}

#[tauri::command]
pub async fn launcher_mail_search(window: WebviewWindow, query: String, inbox: bool, limit: u8) -> Result<Value, String> {
    check(&window)?;
    if query.len() > 1200 { return Err("Enter a shorter Gmail search.".into()); }
    let app = window.app_handle();
    app.state::<Service>()
        .request(app, json!({"op":"gmail_search","query":query,"inbox":inbox,"limit":limit}))
        .await
}

#[tauri::command]
pub async fn launcher_open_mail(window: WebviewWindow, id: String, account: Option<String>) -> Result<(), String> {
    check(&window)?;
    if !(8..=64).contains(&id.len()) || !id.bytes().all(|byte| byte.is_ascii_hexdigit()) {
        return Err("This message has no valid Gmail link.".into());
    }
    let mut url = tauri::Url::parse("https://mail.google.com/mail/u/0/").expect("Gmail base URL");
    if let Some(account) = account.filter(|a| a.len() <= 254 && a.contains('@')) {
        url.set_path("/mail/");
        url.query_pairs_mut().append_pair("authuser", &account);
    }
    url.set_fragment(Some(&format!("all/{id}")));
    let status = tokio::process::Command::new("/usr/bin/open").arg(url.as_str()).status().await
        .map_err(|e| e.to_string())?;
    if status.success() { Ok(()) } else { Err("Could not open Gmail.".into()) }
}

#[derive(serde::Deserialize, serde::Serialize)]
pub(crate) struct RegisteredTool {
    pub id: String,
    pub title: String,
    pub prefix: String,
    pub argument: String,
    pub hint: String,
}

pub(crate) static TOOLS: std::sync::LazyLock<Vec<RegisteredTool>> = std::sync::LazyLock::new(|| {
    serde_json::from_str(include_str!("../../scripts/punkbar-tools.json")).expect("registered tools")
});

pub(crate) fn voice_tool(text: &str) -> Option<Value> {
    let text = text.trim();
    TOOLS.iter().find_map(|spec| {
        let prefix = text.get(..spec.prefix.len())?;
        let rest = &text[spec.prefix.len()..];
        if !prefix.eq_ignore_ascii_case(&spec.prefix) || !rest.starts_with(char::is_whitespace) {
            return None;
        }
        let value = rest.trim().trim_end_matches(['.', '?', '!']);
        (!value.is_empty()).then(|| json!({"id":spec.id,"args":{spec.argument.clone():value}}))
    })
}

#[tauri::command]
pub async fn launcher_bar(window: WebviewWindow, mut request: Value) -> Result<Value, String> {
    check(&window)?;
    request.as_object_mut().ok_or("Invalid Punk Bar request")?
        .insert("op".into(), json!("bar"));
    let app = window.app_handle();
    app.state::<Service>().request(app, request).await
}

#[tauri::command]
pub async fn launcher_calendar(window: WebviewWindow, query: String, authorize: bool) -> Result<Value, String> {
    if !matches!(window.label(), "companion" | "widgets") || authorize || !query.is_empty() { check(&window)?; }
    #[cfg(target_os = "macos")]
    return tauri::async_runtime::spawn_blocking(move || crate::mac_actions::launcher_calendar(query, authorize))
        .await.map_err(|e| e.to_string())?;
    #[cfg(not(target_os = "macos"))]
    Err("Calendar search requires macOS.".into())
}

#[tauri::command]
pub async fn launcher_copy(window: WebviewWindow, text: String) -> Result<(), String> {
    check(&window)?;
    #[cfg(target_os = "macos")]
    return tauri::async_runtime::spawn_blocking(move || crate::mac_actions::launcher_copy(text))
        .await.map_err(|e| e.to_string())?;
    #[cfg(not(target_os = "macos"))]
    Err("Punk Bar clipboard requires macOS.".into())
}

async fn open_link(destination: &str, allow_path: bool) -> Result<(), String> {
    let normalized;
    let target = if allow_path && PathBuf::from(destination).is_absolute() {
        destination
    } else {
        normalized = tauri::Url::parse(destination).map_err(|_| "Enter a valid web link.")?;
        if !matches!(normalized.scheme(), "https" | "http") || !normalized.has_host()
            || !normalized.username().is_empty() || normalized.password().is_some() {
            return Err("Enter an HTTP or HTTPS link without embedded credentials.".into());
        }
        normalized.as_str()
    };
    let status = tokio::process::Command::new("/usr/bin/open").arg("--").arg(target)
        .status().await.map_err(|e| e.to_string())?;
    if status.success() { Ok(()) } else { Err("Could not open link.".into()) }
}

#[tauri::command]
pub async fn launcher_open_url(window: WebviewWindow, url: String) -> Result<(), String> {
    if window.label()!="widgets" {check(&window)?;}
    if url.len() > 3500 { return Err("Enter a shorter web link.".into()); }
    open_link(&url, false).await
}

#[tauri::command]
pub async fn launcher_quicklink(window: WebviewWindow, id: u64, query: Option<String>) -> Result<(), String> {
    check(&window)?;
    let app = window.app_handle();
    let destination = app.state::<Service>().request(app,
        json!({"op":"bar","action":"quicklink_target","item":id,"query":query})).await?;
    open_link(destination.as_str().ok_or("Unknown quicklink")?, true).await
}

#[tauri::command]
pub fn launcher_workflow(window: WebviewWindow, id: String) -> Result<(), String> {
    check(&window)?;
    let recipe = id.strip_prefix("recipe-").and_then(|n| n.parse::<u64>().ok());
    let target = match id.as_str() {
        "mail" | "triage" | "index" | "orders" => id,
        _ => recipe.ok_or("Unknown workflow")?.to_string(),
    };
    show_workflows_at(window.app_handle(), Some(&target))
}

#[tauri::command]
pub async fn launcher_query(
    window: WebviewWindow,
    query: String,
    limit: u8,
    semantic: bool,
    source: Option<String>,
) -> Result<Value, String> {
    check(&window)?;
    if query.len() > 2048 {
        return Err("Search for a shorter phrase".into());
    }
    let app = window.app_handle();
    app.state::<Service>()
        .request(
            app,
            json!({"op":if semantic{"semantic"}else{"lexical"},"query":query,"limit":limit,
                   "source":source.filter(|s| matches!(s.as_str(), "files" | "tabs"))}),
        )
        .await
}
#[tauri::command]
pub async fn launcher_monitor(window: WebviewWindow) -> Result<Value, String> {
    if !matches!(window.label(), "companion" | "widgets") { check(&window)?; }
    let app = window.app_handle();
    app.state::<Service>().request(app, json!({"op":"monitor"})).await
}

#[tauri::command]
pub async fn launcher_progress(window: WebviewWindow) -> Result<Value, String> {
    check(&window)?;
    let app = window.app_handle();
    app.state::<Service>()
        .request(app, json!({"op":"progress"}))
        .await
}
pub fn show_workflows(app: &AppHandle) -> Result<(), String> {
    show_workflows_at(app, None)
}

fn show_workflows_at(app: &AppHandle, workflow: Option<&str>) -> Result<(), String> {
    let url = workflow.map_or("workflows.html".into(), |id| format!("workflows.html?workflow={id}"));
    let window = match app.get_webview_window("workflows") {
        Some(window) => {
            if let Some(id) = workflow {
                window.emit("workflow-focus", id).map_err(|e| e.to_string())?;
            }
            window
        }
        None => tauri::WebviewWindowBuilder::new(app, "workflows", tauri::WebviewUrl::App(url.into()))
            .title("Selflayer Workflows").inner_size(960., 720.).min_inner_size(360., 330.)
            .prevent_overflow_with_margin(tauri::LogicalSize::new(24., 52.))
            .center().build().map_err(|e| e.to_string())?,
    };
    window.show().and_then(|()| window.set_focus()).map_err(|e| e.to_string())
}

#[tauri::command]
pub async fn orders_control(window: WebviewWindow, action:String, shipment:Option<String>) -> Result<Value,String> {
    if window.label()!="widgets" || !matches!(action.as_str(),"status"|"collect"|"refresh"|"enable"|"disable"|"shop_connect"|"shop_disconnect"){
        return Err("Open the Orders widget.".into());
    }
    let app=window.app_handle();
    app.state::<Service>().request(app,json!({"op":"orders","action":action,"shipment":shipment})).await
}
#[tauri::command]
pub async fn workflow_control(window: WebviewWindow, action: String, minutes: Option<u16>) -> Result<Value, String> {
    if window.label() != "workflows" || !matches!(action.as_str(),
        "status" | "enable" | "disable" | "run" | "interval" | "engine_gguf" | "engine_studio" | "away_on" | "away_off" | "index_on" | "index_off" |
        "triage_connect" | "triage_enable" | "triage_disable" | "triage_run" | "triage_reset" |
        "triage_preview" | "triage_sort" | "triage_apply" | "triage_send" | "triage_folder" | "triage_macos" | "triage_sample") {
        return Err("Open the Workflows widget.".into());
    }
    let app = window.app_handle();
    app.state::<Service>().request(app, json!({"op":"workflow", "action":action, "minutes":minutes})).await
}

#[tauri::command]
pub async fn mail_workflow(window: WebviewWindow, action: String) -> Result<Value, String> {
    if window.label() != "settings" || !matches!(action.as_str(), "status" | "enable" | "disable" | "run" | "away_on" | "away_off") {
        return Err("Open Workflows in Selflayer Settings".into());
    }
    let app = window.app_handle();
    app.state::<Service>().request(app, json!({"op":"mail_workflow","action":action})).await
}
#[tauri::command]
pub async fn launcher_thumbnail(window: WebviewWindow, id: u64) -> Result<Value, String> {
    check(&window)?;
    let app = window.app_handle();
    app.state::<Service>()
        .request(app, json!({"op":"thumb","file":id}))
        .await
}
#[tauri::command]
pub async fn launcher_connect_browser(window: WebviewWindow) -> Result<(), String> {
    if window.label() != "settings" { return Err("Connect Chrome from Selflayer Settings.".into()); }
    let resources = window.app_handle().path().resource_dir().map_err(|e| e.to_string())?;
    let extension = resources.join("chrome-tabs");
    if !extension.join("manifest.json").is_file() {
        return Err("Open the installed Selflayer app to connect Chrome.".into());
    }
    let installed = tokio::process::Command::new("/usr/bin/python3").arg("-IB")
        .arg(resources.join("setup/setup-tabs.py")).output().await.map_err(|e| e.to_string())?;
    if !installed.status.success() { return Err("Chrome’s local tab connection could not be registered.".into()); }
    let opened = tokio::process::Command::new("/usr/bin/open").arg("-R").arg(extension)
        .status().await.map_err(|e| e.to_string())?;
    if !opened.success() { return Err("Open Selflayer.app/Contents/Resources/chrome-tabs in Finder.".into()); }
    Ok(())
}

#[tauri::command]
pub async fn launcher_open(window: WebviewWindow, id: u64, reveal: bool) -> Result<(), String> {
    check(&window)?;
    let app = window.app_handle();
    if id >= 1 << 52 {
        if reveal { return Err("An open tab has no Finder location.".into()); }
        app.state::<Service>().request(app, json!({"op":"tab_focus","file":id})).await?;
        return dismiss(&window);
    }
    let path = app
        .state::<Service>()
        .request(app, json!({"op":"resolve","file":id}))
        .await?;
    let path = path.as_str().ok_or("Missing file")?;
    let mut open = Command::new("/usr/bin/open");
    if reveal {
        open.arg("-R");
    }
    let status = open.arg(path).status().map_err(|e| e.to_string())?;
    if !status.success() {
        return Err("macOS could not open this file".into());
    }
    dismiss(&window)
}
#[tauri::command]
pub async fn launcher_attach(window: WebviewWindow, ids: Vec<u64>) -> Result<(), String> {
    check(&window)?;
    if ids.is_empty() || ids.len() > 4 { return Err("Select one to four documents.".into()); }
    let app = window.app_handle();
    let session = chat::session(app);
    let service = app.state::<Service>();
    let opening = service.presentation.load(Ordering::SeqCst);
    let reply = service.request(app, json!({"op":"attach","files":ids})).await?;
    if opening != service.presentation.load(Ordering::SeqCst) || !window.is_visible().unwrap_or(false) {
        return Ok(());
    }
    let files = serde_json::from_value(reply).map_err(|_| "Could not prepare the selected files.")?;
    chat::stage_files(app, session, files)?;
    dismiss(&window)
}

#[tauri::command]
pub fn launcher_ask(window: WebviewWindow, question: String) -> Result<(), String> {
    check(&window)?;
    chat::typed_question(window.app_handle(), &question)?;
    dismiss(&window)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn tab_questions_require_an_explicit_target_in_either_language() {
        assert_eq!(tab_query("Look at my tabs, tell me about EME").as_deref(), Some("tell me about eme"));
        assert_eq!(tab_query("/tabs EME").as_deref(), Some("eme"));
        assert_eq!(tab_query("Найди в моих вкладках бинарный поиск").as_deref(),Some("бинарный поиск"));
        for question in ["What are browser tabs?", "search my tabstop", "How do I look at my tabs?", "/tabs"] {
            assert_eq!(tab_query(question),None);
        }
    }
    #[test]
    fn expanding_results_keeps_the_input_just_above_center_and_the_footer_on_screen() {
        for work_height in [480., 768., 900., 1440.] {
            let (top, empty) = vertical_frame(work_height, 68);
            let (expanded_top, expanded) = vertical_frame(work_height, 706);
            assert_eq!(empty, 68.);
            assert!((top + empty / 2. - 0.46 * work_height).abs() < 0.01);
            assert_eq!(expanded_top, top);
            assert!(expanded > empty && expanded_top + expanded <= work_height - 15.99);
        }
    }
    #[test]
    fn voice_uses_registered_argument_names_and_whole_prefixes() {
        for spec in TOOLS.iter() {
            let utterance = format!("{} {}.", spec.prefix.to_uppercase(), spec.hint);
            assert_eq!(voice_tool(&utterance), Some(json!({"id":spec.id,"args":{spec.argument.clone():spec.hint}})));
        }
        assert_eq!(voice_tool("converter for miles"), None);
        assert_eq!(voice_tool("convert 🎙 to text"), Some(json!({"id":"convert","args":{"expression":"🎙 to text"}})));
        assert_eq!(voice_tool("😀😀"), None);
    }

    #[test]
    fn launcher_preserves_either_custom_dictation_command_space_chord() {
        for chord in ["cmd+space", "cmd_right+space", "cmd_left+space"] {
            assert_eq!(shortcut(chord), "alt+cmd+space");
        }
        assert_eq!(shortcut("cmd_right"), "cmd+space");
    }
}
