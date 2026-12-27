#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]
mod ambient;
mod audio;
mod chat;
mod companion;
mod connectors;
mod weather;
mod connections;
mod conversations;
mod delivery;
mod desktop;
mod engine;
mod finish;
mod gguf;
mod launcher;
mod live;
#[cfg(test)]
mod local_ai;
#[cfg(target_os = "macos")]
mod mac_actions;
mod menubar;
#[cfg(target_os = "macos")]
mod memory_pressure;
mod models;
mod training;
#[cfg(target_os = "macos")]
mod notifications;
#[cfg(target_os = "macos")]
mod overlay;
mod preview;
mod projects;
mod response_input;
mod screen;
use finish::Mode;

use handy_keys::{Hotkey, HotkeyManager, HotkeyState};
use serde::{Deserialize, Serialize};
use std::{
    sync::{
        atomic::{AtomicU64, AtomicU8, Ordering},
        mpsc, Arc, Mutex,
    },
    time::{Duration, Instant},
};
use tauri::{Emitter, Manager};

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
struct Settings {
    #[serde(default)]
    autonomy: companion::Autonomy,
    #[serde(default)]
    app_style: bool,
    #[serde(default)]
    disable_live_glass: bool,
    shortcut: String,
    #[serde(default)]
    s1_cleanup: bool,
    #[serde(default = "default_language")]
    language: String,
}
fn default_language() -> String {
    "en_ru".into()
}
impl Default for Settings {
    fn default() -> Self {
        Self {
            autonomy: companion::Autonomy::default(),
            app_style: false,
            disable_live_glass: false,
            s1_cleanup: false,
            language: default_language(),
            shortcut: if cfg!(target_os = "macos") {
                "cmd_right"
            } else {
                "ctrl+space"
            }
            .into(),
        }
    }
}
impl Settings {
    fn dictation_mode(&self, requested: Mode) -> Mode {
        if requested == Mode::Dictation && self.s1_cleanup {
            Mode::Cleanup
        } else {
            requested
        }
    }
    fn speech_model(&self) -> String { "nemotron".into() }
    fn capture_shortcuts(&self) -> screen::CaptureShortcuts {
        screen::CaptureShortcuts::for_dictation(self.shortcut.parse().ok())
    }
    fn new_chat_shortcut(&self) -> &'static str {
        self.available_chord(chat::NEW_CHAT_SHORTCUT,chat::ALTERNATE_NEW_CHAT_SHORTCUT)
    }
    fn available_chord(&self, first:&'static str, alternate:&'static str) -> &'static str {
        let preferred: Hotkey = first.parse().expect("built-in shortcut");
        if self.shortcut.parse::<Hotkey>().is_ok_and(|dictation| {
            preferred.key == dictation.key && preferred.modifiers.matches(dictation.modifiers)
        }) {
            alternate
        } else {
            first
        }
    }
    fn validate(&self) -> Result<Hotkey, String> {
        if !["en_ru", "en", "ru"].contains(&self.language.as_str()) {
            return Err("Choose EN + RU, English, or Russian".into());
        }
        let raw: Hotkey = self
            .shortcut
            .parse()
            .map_err(|e: handy_keys::Error| e.to_string())?;
        let mut bindings = vec![raw];
        if cfg!(target_os = "macos") {
            bindings.push(
                "alt+cmd_right"
                    .parse()
                    .map_err(|e: handy_keys::Error| e.to_string())?,
            );
        }
        for reserved in [chat::TOGGLE_SHORTCUT] {
            bindings.push(
                reserved
                    .parse()
                    .map_err(|e: handy_keys::Error| e.to_string())?,
            );
        }
        let escape: Hotkey = "escape"
            .parse()
            .map_err(|e: handy_keys::Error| e.to_string())?;
        for (i, binding) in bindings.iter().enumerate() {
            if *binding == escape {
                return Err("Escape is reserved for cancellation".into());
            }
            for other in &bindings[..i] {
                if binding.key == other.key
                    && (binding.modifiers.matches(other.modifiers)
                        || other.modifiers.matches(binding.modifiers))
                {
                    return Err("Choose a different shortcut; this one is reserved for Mac actions or chat.".into());
                }
            }
        }
        Ok(raw)
    }
}

fn keyboard_hook_allowed(permission: bool, capturing: bool, security_ui: bool) -> bool {
    permission && !capturing && !security_ui
}
fn security_ui_active() -> bool {
    #[cfg(target_os = "macos")]
    {
        let id = objc2_app_kit::NSWorkspace::sharedWorkspace()
            .frontmostApplication()
            .and_then(|app| app.bundleIdentifier())
            .map(|id| id.to_string())
            .unwrap_or_default();
        [
            "com.apple.systempreferences",
            "com.apple.SecurityAgent",
            "com.apple.CoreServicesUIAgent",
            "com.apple.loginwindow",
        ]
        .contains(&id.as_str())
    }
    #[cfg(not(target_os = "macos"))]
    {
        false
    }
}
#[derive(Clone, PartialEq, Serialize)]
struct Status {
    phase: String,
    text: String,
    message: String,
    level: f32,
    seconds: u64,
    accessible: bool,
    microphone_allowed: bool,
    ambient: bool,
    live: bool,
    ambient_capturing: bool,
    settings: Settings,
    capture_shortcuts: screen::CaptureShortcuts,
    new_chat_shortcut: &'static str,
    profile_shortcut: &'static str,
    launcher_shortcut: &'static str,
    #[serde(skip)]
    speech_residency: SpeechResidency,
}
#[derive(Clone, Copy, Default, PartialEq)]
enum SpeechResidency {
    #[default]
    Cold,
    Loading,
    Warm,
}
impl Status {
    fn island_changed(&self, before: &Self) -> bool {
        self.phase != before.phase || self.ambient != before.ambient || self.live != before.live
            || self.ambient_capturing != before.ambient_capturing
            || self.message != before.message || self.level != before.level
    }

    fn settings_changed(&self, before: &Self) -> bool {
        self.settings != before.settings
            || self.phase != before.phase
            || self.message != before.message
            || self.accessible != before.accessible
            || self.microphone_allowed != before.microphone_allowed
            || self.ambient != before.ambient
    }
}
impl Default for Status {
    fn default() -> Self {
        Self {
            phase: "loading".into(),
            text: String::new(),
            message: "Preparing speech model. First use downloads the model.".into(),
            level: 0.0,
            seconds: 0,
            accessible: false,
            microphone_allowed: false,
            ambient: false,
            live: false,
            ambient_capturing: false,
            settings: Settings::default(),
            capture_shortcuts: screen::CaptureShortcuts::default(),
            new_chat_shortcut: chat::NEW_CHAT_SHORTCUT,
            profile_shortcut: chat::profiles::SHORTCUT,
            launcher_shortcut: "cmd+space",
            speech_residency: SpeechResidency::default(),
        }
    }
}
enum Control {
    Start(Mode),
    Stop(Mode),
    AbortGesture(Mode),
    Shutdown,
    Cancel,
    Capture(bool),
    SuspendHook(mpsc::Sender<()>),
    BindCommand(String,String,tokio::sync::oneshot::Sender<Result<(),String>>),
    Change(Settings, mpsc::Sender<Result<(), String>>),
    Retry,
    ToggleLive,
    LiveInterrupted(u64, &'static str),
    LiveDone(u64, Result<live::Outcome, String>),
    PauseTask,
    StopAmbient,
}
struct AppState {
    tx: mpsc::Sender<Control>,
    status: Arc<Mutex<Status>>,
    speech_state: Arc<AtomicU8>,
    generation: Arc<AtomicU64>,
}
static HUD_LAYOUT_REVISION: AtomicU64 = AtomicU64::new(0);

#[tauri::command]
fn hud_layout(
    window: tauri::WebviewWindow,
    height: f64,
    regions: Vec<response_input::HitRect>,
    revision: u64,
) -> Result<(), String> {
    if window.label() != "island"
        || response_input::hud_height(height, "transcribing").is_err()
        || regions.len() > 1
        || regions.iter().any(|r| {
            !r.valid() || r.x < 0.0 || r.y < 0.0 || r.x + r.width > 300.0 || r.y + r.height > height
        })
    {
        return Err("Invalid transcript card layout".into());
    }
    if revision < HUD_LAYOUT_REVISION.fetch_max(revision, Ordering::SeqCst) {
        return Ok(());
    }
    let app = window.app_handle().clone();
    let target = app.clone();
    app.run_on_main_thread(move || {
        if HUD_LAYOUT_REVISION.load(Ordering::SeqCst) != revision {
            return;
        }
        let height = {
            let state = target.state::<AppState>();
            let status = state.status.lock().unwrap_or_else(|e| e.into_inner());
            response_input::hud_height(height, &status.phase).unwrap_or(64.0)
        };
        *target
            .state::<response_input::InputRegions>()
            .hud_controls
            .lock()
            .unwrap_or_else(|e| e.into_inner()) = if height > 64.0 { regions } else { Vec::new() };
        #[cfg(target_os = "macos")]
        {
            overlay::layout_island(&target, height);
            overlay::refresh_response_input(&target);
        }
        #[cfg(not(target_os = "macos"))]
        if let Some(window) = target.get_webview_window("island") {
            if let (Ok(position), Ok(size), Ok(scale)) = (
                window.outer_position(),
                window.outer_size(),
                window.scale_factor(),
            ) {
                let _ = window.set_size(tauri::LogicalSize::new(300.0, height));
                let _ = window.set_position(tauri::PhysicalPosition::new(
                    position.x,
                    position.y + size.height as i32 - (height * scale) as i32,
                ));
            }
        }
    })
    .map_err(|e| e.to_string())
}
struct Shortcuts {
    manager: HotkeyManager,
    dictation: handy_keys::HotkeyId,
    command: Option<handy_keys::HotkeyId>,
    chat: Option<handy_keys::HotkeyId>,
    new_chat: Option<handy_keys::HotkeyId>,
    profile: Option<handy_keys::HotkeyId>,
    screenshot: Option<ScreenshotShortcuts>,
}
struct ScreenshotShortcuts {
    commands: desktop::Registered,
    launcher: Option<handy_keys::HotkeyId>,
    manager: HotkeyManager,
    bindings: Vec<(
        handy_keys::HotkeyId,
        screen::CaptureMode,
        screen::CaptureArea,
    )>,
}

#[tauri::command]
fn status(state: tauri::State<AppState>) -> Status {
    state
        .status
        .lock()
        .unwrap_or_else(|e| e.into_inner())
        .clone()
}
#[tauri::command]
fn capture_shortcut(active: bool, state: tauri::State<AppState>) -> Result<(), String> {
    state
        .tx
        .send(Control::Capture(active))
        .map_err(|e| e.to_string())
}
#[tauri::command]
fn retry(state: tauri::State<AppState>) -> Result<(), String> {
    state.tx.send(Control::Retry).map_err(|e| e.to_string())
}
#[tauri::command]
async fn save_settings(
    window: tauri::WebviewWindow,
    settings: Settings,
    state: tauri::State<'_, AppState>,
) -> Result<(), String> {
    if window.label() != "settings" { return Err("Use Selflayer Settings.".into()); }
    settings.validate()?;
    let (tx, rx) = mpsc::channel();
    state
        .tx
        .send(Control::Change(settings, tx))
        .map_err(|e| e.to_string())?;
    tauri::async_runtime::spawn_blocking(move || {
        rx.recv_timeout(Duration::from_secs(5))
            .map_err(|e| e.to_string())?
    })
    .await
    .map_err(|e| e.to_string())?
}
async fn request_accessibility(app: &tauri::AppHandle) -> Result<(), String> {
    let (reply, released) = mpsc::channel();
    app.state::<AppState>()
        .tx
        .send(Control::SuspendHook(reply))
        .map_err(|e| e.to_string())?;
    tauri::async_runtime::spawn_blocking(move || {
        released
            .recv_timeout(Duration::from_secs(3))
            .map_err(|e| e.to_string())
    })
    .await
    .map_err(|e| e.to_string())??;
    // Release the hook before opening the system consent UI.
    macos_accessibility_client::accessibility::application_is_trusted_with_prompt();
    Ok(())
}

#[tauri::command]
async fn permissions(app: tauri::AppHandle) -> Result<(), String> {
    #[cfg(target_os = "macos")]
    {
        request_accessibility(&app).await?;
        tauri::async_runtime::spawn_blocking(|| {
            std::process::Command::new(engine::helper())
                .arg("--microphone")
                .status()
                .map_err(|e| e.to_string())?;
            if audio::microphone_permission() != "authorized" {
                std::process::Command::new("open")
                    .arg("x-apple.systempreferences:com.apple.preference.security?Privacy_Microphone")
                    .status()
                    .map_err(|e| e.to_string())?;
                Ok(())
            } else {
                handy_keys::open_accessibility_settings().map_err(|e| e.to_string())
            }
        })
        .await
        .map_err(|e| e.to_string())??;
    }
    Ok(())
}

fn publish(app: &tauri::AppHandle, shared: &Arc<Mutex<Status>>, current: &mut Status) {
    let residency = app.state::<AppState>().speech_state.load(Ordering::SeqCst);
    current.speech_residency = match (current.phase.as_str(), residency) {
        ("loading", _) | (_, 1) => SpeechResidency::Loading,
        (_, 2) => SpeechResidency::Warm,
        _ => SpeechResidency::Cold,
    };
    let previous = {
        let mut stored = shared.lock().unwrap_or_else(|e| e.into_inner());
        if *stored == *current {
            return;
        }
        std::mem::replace(&mut *stored, current.clone())
    };
    if previous.phase != current.phase {
        let busy = !matches!(current.phase.as_str(), "idle" | "success" | "error" | "ambient_listening");
        training::set_busy(app, busy);
        launcher::set_busy(app, busy);
        let generation = app.state::<AppState>().generation.load(Ordering::SeqCst);
        diagnostic(
            app,
            &format!(
                "phase={} -> {} generation={generation}",
                previous.phase, current.phase
            ),
        );
    }
    if current.phase != previous.phase || current.live != previous.live || current.message != previous.message {
        let _ = app.emit_to("companion", "live-status", serde_json::json!({
            "live":current.live, "phase":current.phase, "message":if current.live { &current.message } else { "" }
        }));
    }
    #[cfg(target_os = "macos")]
    if previous.settings.disable_live_glass != current.settings.disable_live_glass {
        overlay::set_live_glass(app, !current.settings.disable_live_glass);
    }
    let settings_changed = current.settings_changed(&previous);
    if settings_changed {
        let _ = app.emit_to("settings", "settings-status", &*current);
    }
    // AppKit draws live levels on macOS. Avoid serializing long drafts on every meter tick.
    if current.text != previous.text || current.phase != previous.phase
        || current.message != previous.message || (!cfg!(target_os = "macos") && current.level != previous.level)
    {
        let _ = app.emit_to("island", "hud-status", serde_json::json!({
            "phase": current.phase, "message": current.message, "level": current.level, "text": current.text
        }));
    }
    #[cfg(target_os = "macos")]
    if current.island_changed(&previous) || current.text != previous.text {
        overlay::update_recording(app);
    }
    if previous.phase != current.phase {
        match current.phase.as_str() {
            // The native recorder sends Started only after retaining actual PCM.
            // Never invite speech while the microphone is still opening.
            "recording" | "error" => island(app, true),
            "arming" => island(app, false),
            _ => (),
        }
    }
    if settings_changed || previous.speech_residency != current.speech_residency {
        menubar::update(app, current);
    }
}
struct RuntimeDirectory(std::path::PathBuf);

fn diagnostic(app: &tauri::AppHandle, message: &str) {
    use std::io::Write;
    if let Some(directory) = app.try_state::<RuntimeDirectory>() {
        let directory = &directory.0;
        let path = directory.join("runtime.log");
        if std::fs::metadata(&path).is_ok_and(|info| info.len() > 1_048_576) {
            let _ = std::fs::rename(&path, directory.join("runtime.previous.log"));
        }
        if let Ok(mut file) = std::fs::OpenOptions::new()
            .create(true)
            .append(true)
            .open(path)
        {
            let time = std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap_or_default()
                .as_millis();
            let _ = writeln!(file, "{time} {message}");
        }
    }
}
fn island(app: &tauri::AppHandle, visible: bool) {
    let _ = app.emit_to("island", "hud-visibility", visible);
    #[cfg(target_os = "macos")]
    overlay::show(app, visible);
    #[cfg(not(target_os = "macos"))]
    if let Some(window) = app.get_webview_window("island") {
        if visible {
            if let Some(monitor) = window
                .cursor_position()
                .ok()
                .and_then(|point| window.monitor_from_point(point.x, point.y).ok().flatten())
                .or_else(|| window.primary_monitor().ok().flatten())
            {
                let scale = monitor.scale_factor();
                let width = monitor.size().width as f64 / scale;
                let height = monitor.size().height as f64 / scale;
                let origin = monitor.position();
                let _ = window.set_position(tauri::LogicalPosition::new(
                    origin.x as f64 / scale + (width - 300.0) / 2.0,
                    origin.y as f64 / scale + height - 92.0,
                ));
            }
            if let Err(error) = window.show() {
                diagnostic(app, &format!("Island show failed: {error}"));
            }
        } else {
            let _ = window.hide();
        }
    }
}
fn accessible() -> bool {
    #[cfg(target_os = "macos")]
    {
        handy_keys::check_accessibility()
    }
    #[cfg(not(target_os = "macos"))]
    {
        true
    }
}

fn pipeline_busy(phase: &str) -> bool {
    matches!(
        phase,
        "arming" | "recording" | "transcribing" | "cleaning" | "deciding" | "delivering"
    )
}
fn recording_limit(seconds: u64, mode: Mode) -> Option<Control> {
    (seconds >= 120).then_some(Control::Stop(mode))
}
fn stale_activation(state: HotkeyState, age: Duration) -> bool {
    state == HotkeyState::Pressed && age > Duration::from_millis(250)
}
fn completed_gesture(requested: Mode, commands: &std::collections::VecDeque<Control>) -> bool {
    commands.iter().any(|command| {
        matches!(command, Control::Stop(mode) | Control::AbortGesture(mode) if *mode == requested)
            || matches!(command, Control::Cancel | Control::Shutdown)
    })
}
fn take_armed_audio(
    armed: &mut Option<(u64, Instant)>,
    generation: u64,
    recording: bool,
    now: Instant,
) -> Option<u64> {
    let (id, at) = (*armed)?;
    if id != generation || !recording {
        *armed = None;
        return None;
    }
    if now < at {
        return None;
    }
    armed.take().map(|(id, _)| id)
}

fn controller(
    app: tauri::AppHandle,
    rx: mpsc::Receiver<Control>,
    shared: Arc<Mutex<Status>>,
    path: std::path::PathBuf,
) {
    let settings = std::fs::read(&path)
        .ok()
        .and_then(|data| serde_json::from_slice::<Settings>(&data).ok())
        .filter(|s| s.validate().is_ok())
        .unwrap_or_default();
    let mut current = Status {
        capture_shortcuts: settings.capture_shortcuts(),
        new_chat_shortcut: settings.new_chat_shortcut(),
        profile_shortcut: settings.available_chord(chat::profiles::SHORTCUT,chat::profiles::ALTERNATE),
        launcher_shortcut: launcher::shortcut(&settings.shortcut),
        settings,
        ..Status::default()
    };
    let generation = app.state::<AppState>().generation.clone();
    let (audio_jobs, audio_replies) = audio::start_worker(generation.clone());
    let (jobs, replies) = engine::start_with_state(
        generation.clone(),
        app.state::<AppState>().speech_state.clone(),
    );
    let prepare = |current: &Status| {
        let _ = jobs.send(engine::Job {
            in_memory: false,
            generation: generation.load(Ordering::SeqCst),
            model: current.settings.speech_model(),
            language: current.settings.language.clone(),
            audio: None,
            final_result: false,
        });
    };
    prepare(&current);
    let root = path
        .parent()
        .unwrap_or(std::path::Path::new("."))
        .to_path_buf();
    let (finish_jobs, finish_replies) = finish::start_with_launcher(root, generation.clone(), Some(app.clone()));
    let (delivery_jobs, delivery_replies) = delivery::start(generation.clone(),app.state::<desktop::Desktop>().last.clone());
    let mut mode = Mode::Dictation;
    let mut voice_session = 0;
    let mut original_context = None;
    let mut recoverable=Arc::new(std::sync::atomic::AtomicBool::new(false));
    #[cfg(target_os = "macos")]
    let window_watcher = mac_actions::WindowWatcher::start().ok();
    #[cfg(target_os = "macos")]
    let mut window_history = mac_actions::WindowHistory::default();
    #[cfg(target_os = "macos")]
    let mut command_context = serde_json::Value::Null;
    let mut keys: Option<Shortcuts> = None;
    let mut live_queue = live::Queue::default();
    let mut live_armed = false;
    let mut escape = None;
    let mut recording = false;
    let mut pending_start = None;
    let mut armed_audio = None;
    let mut started = Instant::now();
    let mut drafts = preview::Cadence::new(Instant::now());
    let mut activation_started = Instant::now();
    let mut released_at = None;
    let mut first_draft_visible = false;
    let mut emitted = Instant::now();
    let mut action_refreshes = 0;
    let mut capture = false;
    let mut hide_at = None;
    let mut key_retry = Instant::now() - Duration::from_secs(2);
    publish(&app, &shared, &mut current);
    loop {
        let loop_started = Instant::now();
        let mut commands: std::collections::VecDeque<Control> = rx.try_iter().collect();
        #[cfg(target_os = "macos")]
        if let Some(watcher) = &window_watcher {
            watcher.poll(&mut window_history);
        }
        if key_retry.elapsed() > Duration::from_secs(1) {
            let permission = accessible();
            if permission != current.accessible {
                diagnostic(&app, &format!("Accessibility: {permission}"));
            }
            current.accessible = permission;
            let microphone = audio::microphone_permission();
            let microphone_allowed = microphone == "authorized";
            if microphone_allowed != current.microphone_allowed {
                diagnostic(&app, &format!("Microphone permission: {microphone}"));
            }
            current.microphone_allowed = microphone_allowed;
            // An explicit Live session is foreground work. Background pressure
            // limits must not silently cancel the microphone or discard its queue.
            if current.ambient && !microphone_allowed {
                commands.push_front(Control::LiveInterrupted(generation.load(Ordering::SeqCst), "Microphone access was lost."));
            }
            let hook_allowed = keyboard_hook_allowed(permission, capture, security_ui_active());
            if !hook_allowed {
                if keys.is_some() && (recording || current.ambient || pipeline_busy(&current.phase)) {
                    commands.push_back(if current.live {
                        let reason = if !permission { "Accessibility access was lost." }
                            else { "Keyboard control paused in a protected window." };
                        Control::LiveInterrupted(generation.load(Ordering::SeqCst), reason)
                    } else { Control::Cancel });
                }
                keys = None;
                escape = None;
                live_armed = false;
            }
            if keys.is_none() && hook_allowed {
                // Listen-only hooks never swallow OS input, particularly during permission changes.
                match HotkeyManager::new().and_then(|m| {
                    let primary = current.settings.shortcut.parse()?;
                    let id = m.register(primary)?;
                    let command = if cfg!(target_os = "macos") {
                        Some(m.register("alt+cmd_right".parse()?)?)
                    } else {
                        None
                    };
                    // AI controls share the single Selflayer response window.
                    let chat = m
                        .register(chat::TOGGLE_SHORTCUT.parse()?)
                        .map_err(|error| {
                            diagnostic(&app, &format!("Response shortcut unavailable: {error}"))
                        })
                        .ok();
                    let new_chat = m
                        .register(current.new_chat_shortcut.parse()?)
                        .map_err(|error| {
                            diagnostic(&app, &format!("New chat shortcut unavailable: {error}"))
                        })
                        .ok();
                    // Consume capture and launcher chords before the foreground app or Spotlight.
                    let profile = m.register(current.profile_shortcut.parse()?)
                        .map_err(|error|diagnostic(&app,&format!("AI profile shortcut unavailable: {error}"))).ok();
                    let screenshot = (|| {
                        let manager = if cfg!(target_os = "macos") {
                            HotkeyManager::new_with_blocking()?
                        } else {
                            HotkeyManager::new()?
                        };
                        let mut bindings = Vec::with_capacity(4);
                        for (key, mode, area) in current.capture_shortcuts.entries() {
                            bindings.push((manager.register(key.parse()?)?, mode, area));
                        }
                        let launcher = if cfg!(target_os = "macos") {
                            manager
                                .register(launcher::shortcut(&current.settings.shortcut).parse()?)
                                .map_err(|error| {
                                    diagnostic(
                                        &app,
                                        &format!("Launcher shortcut unavailable: {error}"),
                                    )
                                })
                                .ok()
                        } else {
                            None
                        };
                        Ok::<_, handy_keys::Error>(ScreenshotShortcuts {
                            commands:desktop::register(&app,&manager,&current.settings),
                            manager,
                            bindings,
                            launcher,
                        })
                    })()
                    .map_err(|error| {
                        diagnostic(&app, &format!("Screenshot shortcut unavailable: {error}"))
                    })
                    .ok();
                    diagnostic(
                        &app,
                        &format!(
                            "AI shortcuts response={:?} new_chat={:?} screenshots={:?}",
                            chat.map(|id| id.as_u32()),
                            new_chat.map(|id| (current.new_chat_shortcut, id.as_u32())),
                            screenshot.as_ref().map(|_| current.capture_shortcuts),
                        ),
                    );
                    Ok(Shortcuts {
                        manager: m,
                        dictation: id,
                        command,
                        chat,
                        new_chat,
                        profile,
                        screenshot,
                    })
                }) {
                    Ok(manager) => {
                        diagnostic(
                            &app,
                            &format!("Shortcut registered: {}", current.settings.shortcut),
                        );
                        keys = Some(manager);
                    }
                    Err(error) => {
                        current.message = format!("Shortcut unavailable: {error}");
                    }
                }
            }
            key_retry = Instant::now();
            publish(&app, &shared, &mut current);
        }
        let mut hook_failed = false;
        if let Some(bindings) = keys.as_ref() {
            let manager = &bindings.manager;
            let id = &bindings.dictation;
            let command_id = &bindings.command;
            loop {
                let event = match manager.try_recv_result() {
                    Ok(Some(event)) => event,
                    Ok(None) => break,
                    Err(_) => {
                        hook_failed = true;
                        break;
                    }
                };
                let age = event.occurred_at.elapsed();
                diagnostic(
                    &app,
                    &format!(
                        "shortcut={} state={:?} age_ms={} phase={}",
                        event.id.as_u32(),
                        event.state,
                        age.as_millis(),
                        current.phase
                    ),
                );
                if capture || stale_activation(event.state, age) {
                    live_armed = false;
                    continue;
                }
                // A plain modifier tap activates on release. A longer chord such
                // as Option-Command-Space must never start screen capture.
                if Some(event.id) == *command_id {
                    match event.state {
                        HotkeyState::Pressed => {
                            live_armed = true;
                            if recording || commands.iter().any(|c| matches!(c, Control::Start(_))) {
                                commands.push_back(Control::AbortGesture(Mode::Dictation));
                            }
                        }
                        HotkeyState::Released => {
                            if std::mem::take(&mut live_armed) && age <= Duration::from_millis(250) {
                                commands.push_back(Control::ToggleLive);
                            }
                        }
                        HotkeyState::Cancelled => live_armed = false,
                    }
                    continue;
                }
                if Some(event.id) == bindings.chat && event.state == HotkeyState::Pressed {
                    chat::toggle(&app);
                } else if Some(event.id) == bindings.profile && event.state==HotkeyState::Pressed {
                    if let Err(e)=chat::profiles::change(&app,chat::profiles::Change::Next){diagnostic(&app,&e);}
                } else if Some(event.id) == bindings.new_chat && event.state == HotkeyState::Pressed
                {
                    chat::new_session(&app);
                } else if Some(event.id) == escape && event.state == HotkeyState::Pressed {
                    commands.push_back(Control::Cancel);
                } else if event.id == *id {
                    let requested = Mode::Dictation;
                    commands.push_back(match event.state {
                        HotkeyState::Pressed => Control::Start(requested),
                        HotkeyState::Released => Control::Stop(requested),
                        HotkeyState::Cancelled => Control::AbortGesture(requested),
                    });
                }
            }
            if let Some(screenshot) = bindings.screenshot.as_ref() {
                loop {
                    let event = match screenshot.manager.try_recv_result() {
                        Ok(Some(event)) => event,
                        Ok(None) => break,
                        Err(_) => {
                            hook_failed = true;
                            break;
                        }
                    };
                    if !capture
                        && event.state == HotkeyState::Pressed
                        && !stale_activation(event.state, event.occurred_at.elapsed())
                    {
                        if let Some(command)=screenshot.commands.get(&event.id) {
                            desktop::fire(&app,command.clone());
                            continue;
                        }
                        if Some(event.id) == screenshot.launcher {
                            if recording
                                || pending_start.is_some()
                                || commands.iter().any(|e| matches!(e, Control::Start(_)))
                            {
                                commands.push_back(Control::Cancel);
                            }
                            launcher::toggle(&app);
                            continue;
                        }
                        let Some(&(_, mode, area)) = screenshot
                            .bindings
                            .iter()
                            .find(|(id, _, _)| *id == event.id)
                        else {
                            continue;
                        };
                        diagnostic(
                            &app,
                            &format!("screenshot shortcut pressed mode={mode:?} area={area:?}"),
                        );
                        if recording
                            || current.ambient
                            || pending_start.is_some()
                            || pipeline_busy(&current.phase)
                            || commands
                                .iter()
                                .any(|event| matches!(event, Control::Start(_)))
                        {
                            commands.push_back(Control::Cancel);
                        }
                        chat::capture_shortcut(&app, mode, area);
                    }
                }
            }
        }
        if hook_failed {
            diagnostic(&app, "Keyboard listener disconnected; recreating hook");
            keys = None;
            escape = None;
            key_retry = Instant::now() - Duration::from_secs(2);
            live_armed = false;
            if current.live {
                commands.push_back(Control::LiveInterrupted(generation.load(Ordering::SeqCst), "Keyboard disconnected. Retry ⌥ + Right ⌘."));
            } else if recording || current.ambient || pipeline_busy(&current.phase) {
                commands.push_back(Control::Cancel);
            }
        }
        while let Some(command) = commands.pop_front() {
            match command {
                Control::Shutdown => {
                    generation.fetch_add(1, Ordering::SeqCst);
                    return;
                }
                Control::PauseTask => {
                    if current.live && live_queue.running {live_queue.pause(&app);}
                }
                Control::StopAmbient => {
                    if current.ambient {
                        commands.push_front(Control::Cancel);
                    }
                }
                Control::ToggleLive => {
                    if current.ambient {
                        commands.push_front(Control::Cancel);
                        continue;
                    }
                    if recording || pipeline_busy(&current.phase) || !cfg!(target_os = "macos") {
                        continue;
                    }
                    if !current.microphone_allowed || !current.accessible || keys.is_none() {
                        let needed = if !current.microphone_allowed { "Microphone" } else { "Accessibility" };
                        current.phase = "error".into();
                        current.message = format!("Live unavailable · Allow {needed} in Privacy & Security.");
                        current.text.clear();
                        hide_at = Some(Instant::now() + Duration::from_secs(7));
                        island(&app, true);
                        publish(&app, &shared, &mut current);
                        continue;
                    }
                    pending_start = None;
                    hide_at = None;
                    mode = Mode::Command;
                    original_context = None;
                    let id = generation.fetch_add(1, Ordering::SeqCst) + 1;
                    current.ambient = true;
                    current.live = true;
                    voice_session = chat::session(&app);
                    current.ambient_capturing = false;
                    current.phase = "ambient_starting".into();
                    current.message = "Live · Starting microphone".into();
                    current.level = 0.0;
                    current.text.clear();
                    if let Some(Shortcuts { manager, .. }) = keys.as_ref() {
                        if escape.is_none() {
                            escape = "escape".parse().ok().and_then(|key| manager.register(key).ok());
                        }
                    }
                    island(&app, false);
                    prepare(&current);
                    let _ = audio_jobs.send(audio::Command::StartAmbient(id));
                    publish(&app, &shared, &mut current);
                }
                Control::AbortGesture(requested) => {
                    if pending_start == Some(requested) {
                        pending_start = None;
                    }
                    if recording && current.settings.dictation_mode(requested) == mode {
                        diagnostic(
                            &app,
                            "Modifier hold became a keyboard chord; cancelling recording",
                        );
                        commands.push_front(Control::Cancel);
                    }
                }
                Control::SuspendHook(reply) => {
                    if current.ambient {
                        commands.push_front(Control::Cancel);
                    }
                    keys = None;
                    escape = None;
                    key_retry = Instant::now();
                    let _ = reply.send(());
                }
                Control::Capture(value) => {
                    if capture == value {
                        continue;
                    }
                    capture = value;
                    if value && current.ambient {
                        commands.push_front(Control::Cancel);
                    }
                    // Release the global hook so the shortcut picker can see
                    // the currently bound key as an ordinary keyboard event.
                    keys = None;
                    escape = None;
                    key_retry = Instant::now() - Duration::from_secs(2);
                }
                Control::BindCommand(id,chord,response) => {
                    let result=desktop::bind(&app,id,chord,&current.settings,keys.as_mut().and_then(|k|k.screenshot.as_mut()));
                    let _=response.send(result);
                }
                Control::Change(settings, response) => {
                    if recording || current.ambient || pipeline_busy(&current.phase) {
                        let _ =
                            response.send(Err("Finish recording before changing settings".into()));
                        continue;
                    }
                    let result = (|| {
                        settings.validate()?;
                        desktop::check_settings(&app,&settings)?;
                        if settings.shortcut != current.settings.shortcut {
                            keys = None;
                            key_retry = Instant::now() - Duration::from_secs(2);
                        }
                        let encoded =
                            serde_json::to_vec_pretty(&settings).map_err(|e| e.to_string())?;
                        std::fs::write(&path, encoded).map_err(|e| e.to_string())?;
                        current.capture_shortcuts = settings.capture_shortcuts();
                        current.new_chat_shortcut = settings.new_chat_shortcut();
                        current.profile_shortcut=settings.available_chord(chat::profiles::SHORTCUT,chat::profiles::ALTERNATE);
                        current.launcher_shortcut = launcher::shortcut(&settings.shortcut);
                        current.settings = settings;
                        Ok(())
                    })();
                    let _ = response.send(result);
                    publish(&app, &shared, &mut current);
                }
                Control::Retry => {
                    if !recording && !current.ambient && !pipeline_busy(&current.phase) && current.phase != "loading" {
                        generation.fetch_add(1, Ordering::SeqCst);
                        current.phase = "loading".into();
                        current.message = "Preparing speech model…".into();
                        prepare(&current);
                        publish(&app, &shared, &mut current);
                    }
                }
                Control::Start(requested) => {
                    // A complete gesture already in the queue is history, not
                    // a request to flash the HUD or open the microphone now.
                    if completed_gesture(requested, &commands) {
                        diagnostic(&app, "Coalesced completed shortcut gesture");
                        continue;
                    }
                    if current.ambient {
                        commands.push_front(Control::Start(requested));
                        commands.push_front(Control::Cancel);
                        continue;
                    }
                    if recording {
                        continue;
                    }
                    if pipeline_busy(&current.phase) {
                        pending_start = Some(requested);
                        current.message =
                            "Finishing the previous request… Keep holding to speak.".into();
                        island(&app, false);
                        publish(&app, &shared, &mut current);
                        continue;
                    }
                    hide_at = None;
                    let id = generation.fetch_add(1, Ordering::SeqCst) + 1;
                    mode = current.settings.dictation_mode(requested);
                    action_refreshes = 0;
                    #[cfg(target_os = "macos")]
                    {
                        recoverable=Arc::new(std::sync::atomic::AtomicBool::new(false));
                        original_context = Some(mac_actions::dictation_context_for_take(id, generation.clone(),Some(recoverable.clone())));
                    }
                    prepare(&current);
                    // Modifier-only shortcuts may become ordinary Command
                    // chords. Disambiguate before touching microphone hardware.
                    let modifier_only = current
                            .settings
                            .validate()
                            .is_ok_and(|key| key.key.is_none());
                    armed_audio = Some((
                        id,
                        Instant::now()
                            + if modifier_only {
                                Duration::from_millis(150)
                            } else {
                                Duration::ZERO
                            },
                    ));
                    recording = true;
                    started = Instant::now();
                    drafts = preview::Cadence::new(started);
                    activation_started = started;
                    released_at = None;
                    first_draft_visible = false;
                    current.phase = "arming".into();
                    current.text.clear();
                    current.level = 0.0;
                    current.message = "Starting microphone…".into();
                    current.seconds = 0;
                    if let Some(Shortcuts { manager, .. }) = keys.as_ref() {
                        if escape.is_none() {
                            escape = "escape"
                                .parse()
                                .ok()
                                .and_then(|key| manager.register(key).ok());
                        }
                    }
                    publish(&app, &shared, &mut current);
                }
                Control::Stop(requested) => {
                    if pending_start == Some(requested) {
                        pending_start = None;
                    }
                    if current.settings.dictation_mode(requested) != mode || !recording {
                        continue;
                    }
                    recording = false;
                    current.level = 0.0;
                    match audio::stop_on_release(&mut armed_audio, &generation, &audio_jobs) {
                        Ok(false) => {
                            current.phase = "idle".into();
                            current.message = "Hold a little longer to speak".into();
                            hide_at = Some(Instant::now() + Duration::from_millis(450));
                            prepare(&current);
                        }
                        Ok(true) => {
                            released_at = Some(Instant::now());
                            current.phase = "transcribing".into();
                            // Keep the last draft visible until the final words arrive.
                            current.message = "Transcribing…".into();
                        }
                        Err(error) => {
                            generation.fetch_add(1, Ordering::SeqCst);
                            current.phase = "error".into();
                            current.message = error;
                            hide_at = Some(Instant::now() + Duration::from_secs(6));
                        }
                    }
                    if current.phase != "transcribing" {
                        if let Some(Shortcuts { manager, .. }) = keys.as_ref() {
                            if let Some(id) = escape.take() {
                                let _ = manager.unregister(id);
                            }
                        }
                    }
                    publish(&app, &shared, &mut current);
                }
                Control::LiveDone(id, _) | Control::LiveInterrupted(id, _)
                    if !current.live || id != generation.load(Ordering::SeqCst) => continue,
                Control::LiveDone(id, Ok(live::Outcome::Assistant(text))) => {
                    let (route, text) = live::assistant_route(&text);
                    mode = route;
                    hide_at = None;
                    island(&app, false);
                    current.text = text.to_owned();
                    current.phase = "deciding".into();
                    current.message = "Live · Working".into();
                    if finish_jobs.send(finish::Job {
                        generation: id, mode, text: text.to_owned(),
                        targets: {
                            #[cfg(target_os = "macos")]
                            { Some(command_context.clone()) }
                            #[cfg(not(target_os = "macos"))]
                            { None }
                        },
                    }).is_err() {
                        commands.push_front(Control::LiveDone(id, Err("Assistant unavailable".into())));
                    }
                    publish(&app, &shared, &mut current);
                }
                Control::LiveDone(_, result) => {
                    live_queue.running = false;
                    live_queue.chat = false;
                    if matches!(&result, Ok(live::Outcome::Interrupted)) {
                        hide_at = None;
                        current.phase = "ambient_listening".into();
                        current.message = "Live · Listening".into();
                        current.text.clear();
                        island(&app, false);
                        publish(&app, &shared, &mut current);
                        continue;
                    }
                    let verified = matches!(&result, Ok(live::Outcome::Action(_)));
                    diagnostic(&app, &format!("Live completed verified={verified} ok={} waiting={}", result.is_ok(), live_queue.waiting()));
                    let (phase, message, text, seconds) = match result {
                        Ok(live::Outcome::Answer(answer)) => ("success", "Live · Listening".into(), answer, 18),
                        Ok(live::Outcome::Action(receipt)) => ("success", "Live · Listening".into(), receipt, 5),
                        Err(reason) => ("error", format!("Live · {reason}"), String::new(), 5),
                        Ok(live::Outcome::Assistant(_) | live::Outcome::Interrupted) => unreachable!(),
                    };
                    current.phase = phase.into();
                    current.message = message;
                    current.text = text;
                    hide_at = Some(Instant::now() + Duration::from_secs(seconds));
                    island(&app, true);
                    publish(&app, &shared, &mut current);
                }
                Control::Cancel | Control::LiveInterrupted(_, _) => {
                    hide_at = None;
                    current.ambient = false;
                    current.live = false;
                    live_queue = live::Queue::default();
                    current.ambient_capturing = false;
                    recording = false;
                    pending_start = None;
                    original_context = None;
                    generation.fetch_add(1, Ordering::SeqCst);
                    drafts.complete();
                    current.phase = "idle".into();
                    current.message = "Cancelled. Ready when you are".into();
                    if let Control::LiveInterrupted(_, reason) = command {
                        current.phase = "error".into();
                        current.message = format!("Live stopped · {reason}");
                        diagnostic(&app, &current.message);
                        hide_at = Some(Instant::now() + Duration::from_secs(7));
                    }
                    current.text.clear();
                    current.level = 0.0;
                    if let Some(Shortcuts { manager, .. }) = keys.as_ref() {
                        if let Some(id) = escape.take() {
                            let _ = manager.unregister(id);
                        }
                    }
                    prepare(&current);
                    island(&app, current.phase == "error");
                    publish(&app, &shared, &mut current);
                }
            }
        }
        if let Some(id) = take_armed_audio(
            &mut armed_audio,
            generation.load(Ordering::SeqCst),
            recording,
            Instant::now(),
        ) {
            let _ = audio_jobs.send(audio::Command::Start(id));
        }
        for reply in audio_replies.try_iter() {
            if reply.generation != generation.load(Ordering::SeqCst) {
                continue;
            }
            match reply.event {
                audio::Event::Stage(stage) => {
                    diagnostic(&app, &format!("Microphone: {stage}"));
                    continue;
                }
                audio::Event::Failed(error) | audio::Event::Started(Err(error)) => {
                    diagnostic(
                        &app,
                        &format!("Microphone failed generation={}: {error}", reply.generation),
                    );
                    current.message = if current.live { format!("Live stopped · {error}") } else { error };
                    recording = false;
                    live_queue = live::Queue::default();
                    current.live = false;
                    current.ambient = false;
                    current.ambient_capturing = false;
                    pending_start = None;
                    generation.fetch_add(1, Ordering::SeqCst);
                    current.phase = "error".into();
                    current.level = 0.0;
                    hide_at = Some(Instant::now() + Duration::from_secs(6));
                    if let Some(Shortcuts { manager, .. }) = keys.as_ref() {
                        if let Some(id) = escape.take() {
                            let _ = manager.unregister(id);
                        }
                    }
                    prepare(&current);
                }
                audio::Event::Started(Ok(())) if current.ambient => {
                    current.ambient_capturing = true;
                    current.phase = "ambient_listening".into();
                    current.message = "Live · Listening".into();
                    diagnostic(&app, "Hands-free microphone ready");
                }
                audio::Event::Started(Ok(())) if recording => {
                    started = Instant::now();
                    drafts = preview::Cadence::new(started);
                    current.phase = "recording".into();
                    current.message = if mode == Mode::Command {
                        "Listening for a Mac command…"
                    } else {
                        "Listening…"
                    }
                    .into();
                    diagnostic(&app, "Microphone ready");
                }
                audio::Event::Stopped(_) | audio::Event::AmbientIdle if current.live => {
                    let _ = app.state::<AppState>().tx.send(Control::LiveInterrupted(reply.generation, "Microphone stream ended."));
                    continue;
                }
                audio::Event::Stopped(Ok(samples)) if samples.len() >= 3200 => {
                    diagnostic(
                        &app,
                        &format!(
                            "Final audio queued generation={} samples={}",
                            reply.generation,
                            samples.len()
                        ),
                    );
                    let _ = jobs.send(engine::Job {
                        in_memory: false,
                        generation: reply.generation,
                        model: current.settings.speech_model(),
                        language: current.settings.language.clone(),
                        audio: Some(samples),
                        final_result: true,
                    });
                }
                audio::Event::Stopped(result) => {
                    generation.fetch_add(1, Ordering::SeqCst);
                    current.phase = if result.is_err() { "error" } else { "idle" }.into();
                    current.message = result
                        .err()
                        .unwrap_or_else(|| "Hold a little longer to speak".into());
                    hide_at = Some(Instant::now() + Duration::from_secs(2));
                    prepare(&current);
                    if let Some(Shortcuts { manager, .. }) = keys.as_ref() {
                        if let Some(id) = escape.take() {
                            let _ = manager.unregister(id);
                        }
                    }
                }
                audio::Event::Preview(Ok(samples)) if recording && samples.len() >= 16000 => {
                    let _ = jobs.send(engine::Job {
                        in_memory: false,
                        generation: reply.generation,
                        model: current.settings.speech_model(),
                        language: current.settings.language.clone(),
                        audio: Some(samples),
                        final_result: false,
                    });
                }
                audio::Event::Preview(Ok(_)) if recording => {
                    drafts.retry_short_audio(Instant::now())
                }
                audio::Event::Preview(_) => drafts.complete(),
                audio::Event::SpeechStarted if current.live => {
                    live_queue.speech_started(reply.generation, generation.clone());
                    if !live_queue.running && hide_at.take().is_some() {
                        current.phase = "ambient_listening".into();
                        current.message = "Live · Listening".into();
                        current.text.clear();
                        island(&app, false);
                    }
                }
                audio::Event::Candidate(samples, end) if current.live => {
                    if live_queue.probe(end) {
                        let _ = jobs.send(engine::Job {
                            in_memory: true, generation: reply.generation, model: current.settings.speech_model(),
                            language: current.settings.language.clone(), audio: Some(samples), final_result: true,
                        });
                    }
                    continue;
                }
                audio::Event::Utterance(Err(error), _) if current.live => {
                    current.phase = "error".into();
                    current.message = error;
                    hide_at = Some(Instant::now() + Duration::from_secs(6));
                    island(&app, true);
                }
                audio::Event::Utterance(Ok(samples), end) if current.live => {
                    if !live_queue.push(samples, end) {
                        diagnostic(&app, "Live queue full. Stopping session.");
                        live_queue = live::Queue::default();
                        let _ = app.state::<AppState>().tx.send(Control::LiveInterrupted(reply.generation, "Voice queue full. Restart Live."));
                        break;
                    }
                    diagnostic(&app, &format!("Live phrase queued waiting={} executing={}",live_queue.waiting(),live_queue.running));
                    if !live_queue.running {
                        current.phase = "transcribing".into();
                        current.text.clear();
                        hide_at = None;
                        island(&app, false);
                    }
                }
                audio::Event::Meter(level) if current.ambient => {
                    current.level = (level * 7.0).clamp(0.0, 1.0);
                    continue;
                }
                audio::Event::Meter(level) if recording => {
                    current.level = (level * 7.0).clamp(0.0, 1.0);
                    continue; // Publish the meter once per UI tick below.
                }
                _ => (),
            }
            publish(&app, &shared, &mut current);
        }
        for reply in replies.try_iter() {
            if reply.generation != generation.load(Ordering::SeqCst) {
                continue;
            }
            if !reply.preparation {
                diagnostic(&app, &format!("Speech generation={} final={} incremental={} audio_samples={} fed_samples={} elapsed_ms={} decode_passes={} ok={}", reply.generation,reply.final_result,reply.incremental,reply.audio_samples,reply.fed_samples,reply.elapsed.as_millis(),reply.decode_passes,reply.result.is_ok()));
            }
            if reply.preparation {
                diagnostic(
                    &app,
                    &format!(
                        "Speech preparation generation={} ok={}",
                        reply.generation,
                        reply.result.is_ok()
                    ),
                );
                if current.phase == "loading" {
                    current.phase = if reply.result.is_ok() {
                        "idle"
                    } else {
                        "error"
                    }
                    .into();
                    current.message = reply
                        .result
                        .err()
                        .unwrap_or_else(|| "Ready when you are".into());
                }
            } else if reply.final_result {
                if current.live {
                    let text = reply.result.unwrap_or_default();
                    if let Some(end) = live_queue.hypothesis(&text) {
                        if live::quick(&text) {
                            let _ = audio_jobs.send(audio::Command::Confirm(reply.generation, end));
                        }
                    } else {
                        live_queue.finish_audio(&app, text);
                    }
                    continue;
                }
                drafts.complete();
                match reply.result {
                    Ok(text) if !text.trim().is_empty() => {
                        if matches!(mode,Mode::Dictation|Mode::Cleanup) && recoverable.load(Ordering::Acquire) {
                            app.state::<desktop::Desktop>().last.lock().unwrap().clone_from(&text);
                        }
                        current.text = text.clone();
                        current.phase = match mode {
                            Mode::Command => "deciding",
                            Mode::Cleanup => "cleaning",
                            Mode::Dictation | Mode::Question => "transcribing",
                        }
                        .into();
                        current.message = match mode {
                            Mode::Command => "Choosing a Mac action…",
                            Mode::Cleanup => "Cleaning up…",
                            Mode::Dictation => "Pasting…",
                            Mode::Question => "Asking AI…",
                        }
                        .into();
                        let _ = finish_jobs.send(finish::Job {
                            generation: reply.generation,
                            mode,
                            text,
                            targets: {
                                #[cfg(target_os = "macos")]
                                {
                                    (mode == Mode::Command).then(|| command_context.clone())
                                }
                                #[cfg(not(target_os = "macos"))]
                                {
                                    None
                                }
                            },
                        });
                    }
                    result => {
                        current.phase = if result.is_err() { "error" } else { "idle" }.into();
                        current.message =
                            result.err().unwrap_or_else(|| "No speech detected".into());
                        hide_at = Some(Instant::now() + Duration::from_secs(5));
                        if let Some(Shortcuts { manager, .. }) = keys.as_ref() {
                            if let Some(id) = escape.take() {
                                let _ = manager.unregister(id);
                            }
                        }
                    }
                }
            } else {
                drafts.complete();
                // Preview failure must never prevent a final attempt or cancel.
                if let Ok(text) = reply.result {
                    if !recording || current.phase != "recording" {
                        continue;
                    }
                    if !text.trim().is_empty() {
                        if !first_draft_visible {
                            diagnostic(&app, &format!("First draft generation={} key_to_text_ms={} capture_to_text_ms={}", reply.generation, activation_started.elapsed().as_millis(), started.elapsed().as_millis()));
                            first_draft_visible = true;
                        }
                        current.text = text;
                    }
                }
            }
            publish(&app, &shared, &mut current);
        }
        for reply in finish_replies.try_iter().chain(delivery_replies.try_iter()) {
            if reply.generation != generation.load(Ordering::SeqCst) {
                continue;
            }
            let result = match reply.result {
                Ok(finish::Output::Spoken(text)) if current.live => {
                    let answer = live::Outcome::Answer(format!("AI · {text}"));
                    let _ = app.state::<AppState>().tx.send(Control::LiveDone(reply.generation, Ok(answer)));
                    continue;
                }
                Ok(finish::Output::Spoken(text)) => Ok(text),
                Ok(finish::Output::PreviewTabs(query)) => {
                    launcher::open_query(&app, format!("Tabs: {query}"));
                    Ok("Check Punk Bar for matching tabs".into())
                }
                Ok(finish::Output::ShowHelp(page)) => {
                    chat::show_settings(&app, Some(page)).map(|()| page.title().into())
                }
                Ok(finish::Output::Text(text)) if mode == Mode::Question => {
                    let sent = chat::voice_question(&app, &text, voice_session, current.live.then_some(reply.generation));
                    if current.live && matches!(sent, Ok(true)) {
                        live_queue.chat = true;
                        continue;
                    }
                    let result = sent.map(|sent| {
                        if sent {
                            current.text = text;
                            "Sent to AI".into()
                        } else {
                            current.text.clear();
                            "Previous question cancelled".into()
                        }
                    });
                    if result.is_ok() {
                        island(&app, false);
                    }
                    result
                }
                Ok(finish::Output::Delivered { text, message }) => {
                    if matches!(mode, Mode::Dictation | Mode::Cleanup) && message == "Pasted" {
                        if let Some(released) = released_at {
                            let elapsed = released.elapsed().as_millis() as u64;
                            diagnostic(
                                &app,
                                &format!(
                                    "Paste finished generation={} release_to_done_ms={elapsed}",
                                    reply.generation
                                ),
                            );
                        }
                    }
                    current.text = text;
                    Ok(message)
                }
                Ok(output) => {
                    current.phase = "delivering".into();
                    current.message = if mode == Mode::Command {
                        "Running Mac action…"
                    } else {
                        "Delivering dictation…"
                    }
                    .into();
                    if let finish::Output::Text(text) = &output {
                        current.text = text.clone();
                    }
                    if delivery_jobs
                        .send(delivery::Job {
                            generation: reply.generation,
                            output,
                            original: original_context.take(),
                        })
                        .is_ok()
                    {
                        publish(&app, &shared, &mut current);
                        continue;
                    }
                    Err("Delivery worker stopped".into())
                }
                Err(error) => Err(error),
            };
            #[cfg(target_os = "macos")]
            if mode == Mode::Command
                && action_refreshes == 0
                && !current.text.to_lowercase().contains("tab")
                && !current.text.to_lowercase().contains("previous")
                && result.as_ref().is_err_and(|e| mac_actions::stale_target(e))
            {
                action_refreshes = 1;
                current.phase = "deciding".into();
                current.message = "Target changed. Refreshing apps and windows…".into();
                let _ = finish_jobs.send(finish::Job {
                    generation: reply.generation,
                    mode,
                    text: current.text.clone(),
                    targets: Some(command_context.clone()),
                });
                publish(&app, &shared, &mut current);
                continue;
            }
            if current.live {
                let result = result.map(live::Outcome::Action);
                let _ = app.state::<AppState>().tx.send(Control::LiveDone(reply.generation, result));
                continue;
            }
            current.phase = if result.is_ok() { "success" } else { "error" }.into();
            current.message = result.unwrap_or_else(|error| error);
            diagnostic(
                &app,
                &format!(
                    "Delivery generation={} status={} message={}",
                    reply.generation, current.phase, current.message
                ),
            );
            if let Some(Shortcuts { manager, .. }) = keys.as_ref() {
                if let Some(id) = escape.take() {
                    let _ = manager.unregister(id);
                }
            }
            hide_at = Some(
                Instant::now()
                    + if current.phase == "error" {
                        Duration::from_secs(8)
                    } else if matches!(mode, Mode::Dictation | Mode::Cleanup)
                        && current.message != "Pasted"
                    {
                        Duration::from_secs(3)
                    } else if mode == Mode::Command {
                        Duration::from_secs(2)
                    } else {
                        Duration::from_millis(450)
                    },
            );
            publish(&app, &shared, &mut current);
        }
        if recording {
            current.seconds = if current.phase == "recording" {
                started.elapsed().as_secs()
            } else {
                0
            };
            if current.phase == "arming" && started.elapsed() > Duration::from_secs(8) {
                recording = false;
                generation.fetch_add(1, Ordering::SeqCst);
                current.phase = "error".into();
                current.message =
                    "Microphone startup stalled. Recorder reset; hold your shortcut to retry."
                        .into();
                diagnostic(
                    &app,
                    "Microphone startup exceeded 8s; stale startup invalidated",
                );
                hide_at = Some(Instant::now() + Duration::from_secs(6));
                prepare(&current);
                if let Some(Shortcuts { manager, .. }) = keys.as_ref() {
                    if let Some(id) = escape.take() {
                        let _ = manager.unregister(id);
                    }
                }
            }
            if current.phase == "recording" && drafts.poll(Instant::now()) {
                diagnostic(
                    &app,
                    &format!(
                        "Draft requested generation={} after_ready_ms={}",
                        generation.load(Ordering::SeqCst),
                        started.elapsed().as_millis()
                    ),
                );
                if audio_jobs
                    .send(audio::Command::Preview(generation.load(Ordering::SeqCst)))
                    .is_err()
                {
                    drafts.complete();
                }
            }
            if let Some(stop) = recording_limit(current.seconds, mode) {
                let _ = app.state::<AppState>().tx.send(stop);
            }
            if emitted.elapsed() > Duration::from_millis(80) {
                publish(&app, &shared, &mut current);
                emitted = Instant::now();
            }
        }
        if current.live && current.ambient_capturing {
            let id = generation.load(Ordering::SeqCst);
            if live_queue.chat && voice_session != chat::session(&app) {
                let _ = app.state::<AppState>().tx.send(Control::LiveInterrupted(id, "The chat session changed."));
                continue;
            }
            if let Some(text) = live_queue.cached() {
                live_queue.finish_audio(&app, text);
            }
            if let Some(samples) = live_queue.next_audio() {
                let _ = jobs.send(engine::Job {
                    in_memory: true, generation: id, model: current.settings.speech_model(),
                    language: current.settings.language.clone(), audio: Some(samples), final_result: true,
                });
            }
            if let Some(turn) = live_queue.next_turn() {
                #[cfg(target_os = "macos")]
                { command_context = window_history.context(); }
                action_refreshes = 0;
                voice_session = chat::session(&app);
                mode = Mode::Command;
                if hide_at.is_none() {
                    current.phase = "deciding".into();
                    current.text.clear();
                    island(&app, false);
                }
                live::start(id, live_queue.turn_token(id), app.clone(), turn);
            }
            if hide_at.is_none() && (live_queue.running || live_queue.waiting() > 0) {
                let pending = live_queue.waiting();
                current.message = if pending == 0 { live_queue.activity.unwrap_or("Live · Working").into() } else { format!("Live · {pending} queued") };
                publish(&app, &shared, &mut current);
            }
        }
        if current.ambient && emitted.elapsed() > Duration::from_millis(80) {
            publish(&app, &shared, &mut current);
            emitted = Instant::now();
        }
        if !recording && !pipeline_busy(&current.phase) {
            if let Some(requested) = pending_start.take() {
                let _ = app.state::<AppState>().tx.send(Control::Start(requested));
            }
        }
        if hide_at.is_some_and(|deadline| Instant::now() >= deadline) {
            island(&app, false);
            hide_at = None;
            if current.message.starts_with("Live ·") || current.message.starts_with("Live stopped ·") || current.message.starts_with("Live unavailable ·") {
                current.phase = if current.live { "ambient_listening" } else { "idle" }.into();
                current.text.clear();
                current.message = if current.live { "Live · Listening".into() } else { String::new() };
                publish(&app, &shared, &mut current);
            }
        }
        if loop_started.elapsed() > Duration::from_millis(100) {
            diagnostic(
                &app,
                &format!(
                    "Slow controller iteration ms={} phase={}",
                    loop_started.elapsed().as_millis(),
                    current.phase
                ),
            );
        }
        std::thread::sleep(Duration::from_millis(15));
    }
}

fn option(flag: &str) -> Option<String> {
    std::env::args()
        .position(|a| a == flag)
        .and_then(|i| std::env::args().nth(i + 1))
}
fn main() {
    #[cfg(target_os = "macos")]
    if let Some(text) = option("--check-paste") {
        let active = Arc::new(AtomicU64::new(0));
        let started = Instant::now();
        let original = mac_actions::dictation_context(0, active.clone())
            .recv_timeout(Duration::from_secs(6))
            .map_err(|_| "Destination check timed out".to_string())
            .and_then(|value| value)
            .and_then(|value| {
                match option("--paste-target") {
                    Some(expected) if value["bundle_id"].as_str() != Some(expected.as_str()) => {
                        return Err("The expected test application is not frontmost".into());
                    }
                    None if value["input"] != true => {
                        return Err(
                            "Focus an editable test field or specify its app with --paste-target"
                                .into(),
                        );
                    }
                    _ => (),
                }
                Ok(value)
            });
        let result = mac_actions::deliver(&text, &original, 0, &active);
        let report = serde_json::json!({"pasted": result.as_ref().is_ok_and(|message| message == "Pasted"), "message":result.as_ref().ok(), "error":result.as_ref().err(), "elapsed_ms":started.elapsed().as_millis(), "paste_target": original.as_ref().ok().and_then(|v| v["paste_target"].as_str()), "ax_role": original.as_ref().ok().and_then(|v| v["role"].as_str())});
        if let Some(path) = option("--paste-report") {
            let _ = std::fs::write(path, report.to_string());
        } else {
            println!("{report}");
        }
        if result.is_err() {
            std::process::exit(1);
        }
        return;
    }
    if std::env::args().any(|arg| arg == "--record-worker") {
        if let Err(error) = audio::run_worker() {
            eprintln!("{error}");
            std::process::exit(1);
        }
        return;
    }
    if let Some(runtime) = option("--check-model-fit") {
        let result=(||{
            let temporary=tempfile::tempdir().map_err(|e|e.to_string())?;
            let state=chat::ChatState::load(temporary.path().join("chat.json"));
            let check=tauri::async_runtime::block_on(chat::benchmark::measure(&state,&runtime))?;
            if let Some(folder)=option("--save-model-check") {
                chat::benchmark::save(std::path::Path::new(&folder),&check)?;
            }
            Ok::<_,String>(check)
        })();
        match result {Ok(v)=>println!("{v}"),Err(e)=>{eprintln!("{e}");std::process::exit(1);}}
        return;
    }
    if let Some(path) = option("--check-vision") {
        let question =
            option("--vision-question").unwrap_or_else(|| "Describe this image briefly.".into());
        match tauri::async_runtime::block_on(chat::check_image(
            std::path::Path::new(&path),
            question,
        )) {
            Ok(value) => println!("{value}"),
            Err(error) => {
                eprintln!("{error}");
                std::process::exit(1);
            }
        }
        return;
    }
    if let Some(cycles) = option("--check-microphone") {
        let result = (|| {
            let cycles = cycles.parse::<u32>().map_err(|e| e.to_string())?;
            let hold = option("--microphone-hold-ms")
                .unwrap_or_else(|| "300".into())
                .parse::<u64>()
                .map_err(|e| e.to_string())?;
            let gap = option("--microphone-gap-ms")
                .unwrap_or_else(|| "0".into())
                .parse::<u64>()
                .map_err(|e| e.to_string())?;
            audio::check_microphone(
                cycles,
                hold,
                gap,
                std::env::args().any(|arg| arg == "--microphone-cancel-between"),
            )
        })();
        let mut value = match result {
            Ok(value) => value,
            Err(error) => serde_json::json!({"microphone":false,"error":error}),
        };
        value["accessibility"] = serde_json::json!(accessible());
        value["microphone_permission"] = serde_json::json!(audio::microphone_permission());
        if let Some(path) = option("--microphone-report") {
            if let Err(error) = std::fs::write(path, value.to_string()) {
                eprintln!("{error}");
                std::process::exit(1);
            }
        }
        println!("{value}");
        if value["microphone"] != true {
            std::process::exit(1);
        }
        return;
    }
    let hud_preview = option("--preview-hud");
    let settings_preview = std::env::args().any(|arg| arg == "--preview-settings");
    let chat_preview = std::env::args().any(|arg| arg == "--preview-chat");
    if hud_preview.as_deref().is_some_and(|phase| {
        ![
            "arming",
            "recording",
            "loading",
            "transcribing",
            "cleaning",
            "deciding",
            "delivering",
            "success",
            "error",
        ]
        .contains(&phase)
    }) {
        eprintln!("Choose a HUD phase: arming, recording, loading, transcribing, cleaning, deciding, delivering, success, error");
        std::process::exit(1);
    }
    #[cfg(target_os = "macos")]
    if let Some(index) = std::env::args()
        .position(|a| a == "--check-text" || a == "--check-command" || a == "--check-commands-file")
    {
        let mode = if std::env::args().nth(index).as_deref() != Some("--check-text") {
            Mode::Command
        } else {
            Mode::Cleanup
        };
        let text = std::env::args().nth(index + 1).unwrap_or_default();
        let root = std::path::PathBuf::from(std::env::var_os("HOME").unwrap_or_default())
            .join("Library/Application Support/com.antonvice.murmur");
        std::env::set_var("WHISPERPUNK_MODELS", root.join("models"));
        let backend = "Unsloth Studio System One";
        let targets = option("--targets-file")
            .map(|path| {
                std::fs::read(path)
                    .map_err(|e| e.to_string())
                    .and_then(|bytes| serde_json::from_slice(&bytes).map_err(|e| e.to_string()))
            })
            .transpose()
            .unwrap_or_else(|e| {
                eprintln!("{e}");
                std::process::exit(1)
            });
        let (jobs, replies) = finish::start(root, Arc::new(AtomicU64::new(0)));
        let texts: Vec<String> =
            if std::env::args().nth(index).as_deref() == Some("--check-commands-file") {
                std::fs::read(&text)
                    .map_err(|e| e.to_string())
                    .and_then(|bytes| serde_json::from_slice(&bytes).map_err(|e| e.to_string()))
                    .unwrap_or_else(|e| {
                        eprintln!("{e}");
                        std::process::exit(1)
                    })
            } else {
                vec![text]
            };
        let batch = option("--check-commands-file").is_some();
        for text in texts {
            let started = Instant::now();
            let _ = jobs.send(finish::Job {
                generation: 0,
                mode,
                text: text.clone(),
                targets: targets.clone(),
            });
            let result = replies
                .recv_timeout(Duration::from_secs(180))
                .map_err(|e| e.to_string())
                .and_then(|r| r.result);
            let output = match result {
                Ok(finish::Output::PreviewTabs(query)) => serde_json::json!({
                    "query": format!("Tabs: {query}"), "executed": false
                }),
                Ok(finish::Output::ShowHelp(page)) => serde_json::json!({
                    "action": page.title(), "panel": page.panel(), "executed": false
                }),
                Ok(finish::Output::Text(cleaned)) => serde_json::json!({"text":cleaned}),
                Ok(finish::Output::Spoken(text)) => serde_json::json!({"spoken":text,"executed":false}),
                Ok(finish::Output::Delivered { text, message }) => {
                    serde_json::json!({"text":text,"message":message})
                }
                Ok(finish::Output::Action(action)) => {
                    serde_json::json!({"action":action.description,"trace":action.trace,"executed":false})
                }
                Err(error) => {
                    if !batch {
                        eprintln!("{error}");
                        std::process::exit(1);
                    }
                    serde_json::json!({"error":error,"executed":false})
                }
            };
            if batch {
                println!(
                    "{}",
                    serde_json::json!({"input":text,"seconds":started.elapsed().as_secs_f64(),"backend":backend,"result":output})
                );
            } else {
                println!("{output}");
            }
        }
        return;
    }
    // Diagnostic path exercises the packaged engine without recording or pasting.
    if let Some(index) = std::env::args().position(|a| a == "--transcribe-file") {
        let result = (|| -> Result<String, String> {
            let path = std::env::args()
                .nth(index + 1)
                .ok_or("Provide a 16 kHz mono WAV")?;
            let reader = hound::WavReader::open(path).map_err(|e| e.to_string())?;
            let spec = reader.spec();
            if spec.channels != 1 || spec.sample_rate != 16000 || spec.bits_per_sample != 16 {
                return Err("Expected 16 kHz mono PCM16 WAV".into());
            }
            let samples = reader
                .into_samples::<i16>()
                .map(|s| s.map(|v| v as f32 / 32768.0))
                .collect::<Result<Vec<_>, _>>()
                .map_err(|e| e.to_string())?;
            let root = std::path::PathBuf::from(std::env::var_os("HOME").unwrap_or_default())
                .join("Library/Application Support/com.antonvice.murmur");
            std::env::set_var("WHISPERPUNK_MODELS", root.join("models"));
            let (jobs, replies) = engine::start(Arc::new(AtomicU64::new(0)));
            let model = String::from("nemotron");
            let language = option("--language").unwrap_or_else(default_language);
            let transcribe = |audio, final_result| -> Result<engine::Reply, String> {
                jobs.send(engine::Job {
                    in_memory: std::env::args().any(|arg| arg == "--in-memory"),
                    generation: 0,
                    model: model.clone(),
                    language: language.clone(),
                    audio,
                    final_result,
                })
                .map_err(|e| e.to_string())?;
                replies
                    .recv_timeout(Duration::from_secs(65))
                    .map_err(|e| e.to_string())
            };
            let streaming = std::env::args().any(|arg| arg == "--stream");
            if streaming {
                transcribe(None, false)?.result?;
                for end in (16_000..samples.len()).step_by(24_000) {
                    transcribe(Some(samples[..end].to_vec()), false)?.result?;
                }
            }
            let released = Instant::now();
            let reply = transcribe(Some(samples), true)?;
            if streaming {
                eprintln!(
                    "{}",
                    serde_json::json!({"final_ms":released.elapsed().as_millis(),"audio_samples":reply.audio_samples,"fed_samples":reply.fed_samples,"incremental":reply.incremental,"decode_passes":reply.decode_passes})
                );
            }
            reply.result
        })();
        match result {
            Ok(text) => println!("{}", serde_json::json!({"text": text})),
            Err(error) => {
                eprintln!("{error}");
                std::process::exit(1);
            }
        }
        return;
    }

    let builder = tauri::Builder::default();
    #[cfg(target_os = "macos")]
    let builder = builder.plugin(tauri_nspanel::init());
    // Visual QA is an isolated, inert window: no hook, microphone, model,
    // settings writes or delivery. It may run beside the installed app.
    let builder = if hud_preview.is_none() && !settings_preview && !chat_preview {
        // macOS services and updaters can launch the running menu-bar app again.
        // Opening the response is an explicit menu, shortcut, or input action.
        builder.plugin(tauri_plugin_single_instance::init(|_, _, _| {}))
    } else {
        builder
    };
    builder
        .invoke_handler(tauri::generate_handler![
            status,
            companion::companion_reply,
            companion::island_cards,
            weather::island_weather,
            weather::weather_places,
            companion::island_panel,
            connections::connection_check,
            connections::connection_action,
            hud_layout,
            capture_shortcut,
            save_settings,
            permissions,
            retry,
            chat::chat_config,
            launcher::mail_workflow,
            launcher::workflow_control,
            launcher::orders_control,
            chat::chat_save_config,
            chat::chat_send,
            live::article::article_review,
            chat::chat_take_inputs,
            chat::chat_remove_file,
            chat::chat_clear_voice_screenshot,
            chat::chat_cancel,
            chat::chat_toggle,
            chat::chat_new_session,
            chat::chat_search,
            chat::chat_page,
            chat::chat_resume,
            chat::chat_delete,
            chat::workbench::harness_request,
            chat::workbench::recipe_request,
            live::workflow::live_workflows,
            chat::workbench::engine_media,
            chat::workbench::launcher_overview,
            models::models_open,
            training::train_open,
            training::studio_train_request,
            projects::project_request,
            training::train_request,
            training::engine_request,
            training::studio_open,
            training::studio_select,
            training::model_hub_request,
            models::models_catalog,
            models::models_install_engine,
            models::models_benchmark,
            models::models_telegram_compact,
            models::models_unload,
            chat::profiles::chat_profiles,
            models::models_select,
            models::models_hub,
            models::models_files,
            chat::chat_hide,
            chat::dictation_settings,
            screen::chat_capture,
            chat::response_hit_regions,
            launcher::launcher_layout,
            desktop::desktop_catalog, desktop::desktop_run, desktop::desktop_bind, desktop::desktop_timers,
            launcher::launcher_hide,
            launcher::launcher_query,
            launcher::launcher_bar,
            launcher::launcher_copy,
            launcher::launcher_calendar,
            launcher::launcher_quicklink,
            launcher::launcher_open_url,
            launcher::launcher_workflow,
            launcher::launcher_apps,
            launcher::launcher_contacts,
            launcher::launcher_open_contact,
            launcher::launcher_mail_search,
            launcher::launcher_open_mail,
            launcher::launcher_app_icon,
            launcher::launcher_open_widget,
            launcher::widget_request,
            connectors::widget_connector,
            launcher::widget_plan,
            launcher::launcher_open_app,
            launcher::launcher_monitor,
            launcher::launcher_progress,
            launcher::launcher_thumbnail,
            launcher::launcher_open,
            launcher::launcher_attach,
            launcher::launcher_connect_browser,
            #[cfg(target_os = "macos")]
            mac_actions::chrome_access,
            launcher::launcher_ask
        ])
        .setup(move |app| {
            let directory = if chat_preview || settings_preview || hud_preview.is_some() {
                if let Some(path) = option("--preview-chat-data") {
                    std::path::PathBuf::from(path)
                } else {
                    let temporary = tempfile::tempdir()?;
                    let path = temporary.path().to_owned();
                    app.manage(temporary);
                    path
                }
            } else {
                app.path().app_data_dir()?
            };
            app.manage(desktop::Desktop::load(&directory)?);
            app.manage(RuntimeDirectory(directory.clone()));
            std::fs::create_dir_all(&directory)?;
            diagnostic(
                app.handle(),
                &format!(
                    "Started {:?}; Accessibility: {}",
                    std::env::current_exe(),
                    accessible()
                ),
            );
            std::env::set_var("WHISPERPUNK_MODELS", directory.join("models"));
            let (tx, rx) = mpsc::channel();
            let shared = Arc::new(Mutex::new(Status::default()));
            app.manage(companion::Desk::default());
            app.manage(AppState {
                tx,
                status: shared.clone(),
                speech_state: Arc::new(AtomicU8::new(0)),
                generation: Arc::new(AtomicU64::new(0)),
            });
            app.manage(live::article::Review::default());
            app.manage(chat::ChatState::load(directory.join("chat.json")));
            app.manage(response_input::InputRegions::default());
            #[cfg(target_os = "macos")]
            overlay::init(app.handle())?;
            if chat_preview {
                if let Some(window) = app.get_webview_window("settings") {
                    let _ = window.hide();
                }
                if std::env::args().any(|arg| arg == "--preview-search") {
                    app.manage(launcher::Service::preview(directory));
                    launcher::toggle(app.handle());
                } else {
                    chat::toggle(app.handle());
                }
                return Ok(());
            }
            if let Some(window) = app.get_webview_window("island") {
                let _ = window.set_ignore_cursor_events(true);
            }
            if settings_preview {
                if let Some(window) = app.get_webview_window("settings") {
                    let _ = window.show();
                }
                let mut preview = Status {
                    phase: "idle".into(),
                    message: "Ready".into(),
                    accessible: true,
                    microphone_allowed: true,
                    ..Status::default()
                };
                publish(app.handle(), &shared, &mut preview);
                return Ok(());
            }
            if let Some(phase) = hud_preview {
                if let Some(window) = app.get_webview_window("settings") {
                    let _ = window.hide();
                }
                let mut preview = Status {
                    message: match phase.as_str() {
                        "arming" => "Starting microphone…",
                        "recording" => "Listening…",
                        "loading" => "Preparing speech model…",
                        "transcribing" => "Transcribing…",
                        "cleaning" => "Cleaning up…",
                        "deciding" => "Choosing a Mac action…",
                        "delivering" => "Delivering dictation…",
                        "success" => "Pasted",
                        _ => "Microphone disconnected. Check your input device.",
                    }
                    .into(),
                    text: option("--preview-text").unwrap_or_else(|| {
                        if ["cleaning", "delivering", "success"].contains(&phase.as_str()) {
                            "A little less typing. A little more flow.".into()
                        } else {
                            String::new()
                        }
                    }),
                    phase,
                    seconds: 7,
                    level: 0.65,
                    accessible: true,
                    microphone_allowed: true,
                    ..Status::default()
                };
                publish(app.handle(), &shared, &mut preview);
                island(app.handle(), true);
                return Ok(());
            }
            #[cfg(target_os = "macos")]
            {
                notifications::init();
                overlay::start_island(app.handle());
            }
            app.manage(launcher::Service::default());
            launcher::set_busy(app.handle(), false);
            menubar::init(app.handle())?;
            chat::profiles::notify(app.handle());
            training::recover(app.handle());
            projects::init(app.handle());
            #[cfg(target_os = "macos")]
            memory_pressure::start(app.handle());
            #[cfg(unix)]
            chat::compact::start(app.handle(), directory.clone());
            let handle = app.handle().clone();
            std::thread::spawn(move || {
                controller(handle, rx, shared, directory.join("settings.json"))
            });
            Ok(())
        })
        .on_window_event(|window, event| {
            #[cfg(target_os = "macos")]
            if window.label() == "launcher" && matches!(event, tauri::WindowEvent::Resized(_) | tauri::WindowEvent::Moved(_)) {
                overlay::launcher_lens(window.app_handle());
            }
            if window.label() == "launcher" && matches!(event, tauri::WindowEvent::Focused(false)) {
                if let Some(view) = window.app_handle().get_webview_window("launcher") {
                    let _ = launcher::dismiss(&view);
                }
            }
            if matches!(window.label(), "chat" | "launcher") {
                if let tauri::WindowEvent::CloseRequested { api, .. } = event {
                    api.prevent_close();
                    let _ = window.hide();
                    #[cfg(target_os = "macos")]
                    if window.label() == "launcher" { overlay::launcher_lens(window.app_handle()); }
                }
            }
            if window.label() == "settings" {
                if matches!(event, tauri::WindowEvent::Focused(false)) {
                    let _ = window
                        .app_handle()
                        .state::<AppState>()
                        .tx
                        .send(Control::Capture(false));
                }
                if let tauri::WindowEvent::CloseRequested { api, .. } = event {
                    api.prevent_close();
                    let _ = window
                        .app_handle()
                        .state::<AppState>()
                        .tx
                        .send(Control::Capture(false));
                    let _ = window.hide();
                }
            }
        })
        .build(tauri::generate_context!())
        .expect("Could not launch Selflayer")
        .run(|app, event| {
            if let tauri::RunEvent::Exit = event {
                #[cfg(target_os = "macos")]
                {
                    overlay::stop_mouse_monitors();
                    overlay::stop_island();
                    if let Some(monitor)=app.try_state::<memory_pressure::Monitor>() {monitor.cancel();}
                }
                if let Some(state) = app.try_state::<chat::ChatState>() {
                    state.cancel();
                }
                // Closing the job channel is not enough while inference is busy;
                // invalidate the generation by cancelling before exiting.
                if let Some(state) = app.try_state::<AppState>() {
                    state.generation.fetch_add(1, Ordering::SeqCst);
                    let _ = state.tx.send(Control::Shutdown);
                }
            }
        });
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn two_minute_limit_stops_the_active_gesture_in_every_mode() {
        for cleanup in [false, true] {
            let settings = Settings {
                s1_cleanup: cleanup,
                ..Default::default()
            };
            for requested in [Mode::Dictation, Mode::Command, Mode::Question] {
                let active = settings.dictation_mode(requested);
                assert!(recording_limit(119, active).is_none());
                for seconds in [120, 121] {
                    assert!(
                        matches!(recording_limit(seconds, active), Some(Control::Stop(stop)) if settings.dictation_mode(stop) == active)
                    );
                }
            }
        }
    }
    #[test]
    fn island_follows_release_and_settles_without_streaming_drafts() {
        let mut status = Status::default();
        for phase in ["recording", "transcribing", "cleaning", "delivering", "success", "idle"] {
            let before = status.clone();
            status.phase = phase.into();
            assert!(status.island_changed(&before));
        }
        let before = status.clone();
        status.text = "private draft".into();
        status.seconds += 1;
        assert!(!status.island_changed(&before));
        status.ambient_capturing = true;
        assert!(status.island_changed(&before));
    }

    #[test]
    fn settings_ignores_meter_drafts_and_timer_but_receives_controls_and_permissions() {
        let initial = Status::default();
        let mut next = Status {
            seconds: 1,
            level: 0.3,
            text: "draft".into(),
            speech_residency: SpeechResidency::Warm,
            ..initial.clone()
        };
        assert!(!next.settings_changed(&initial));
        next.accessible = !initial.accessible;
        assert!(next.settings_changed(&initial));
        for changed in [
            Status {
                phase: "recording".into(),
                ..initial.clone()
            },
            Status {
                microphone_allowed: !initial.microphone_allowed,
                ..initial.clone()
            },
            Status {
                message: "Ready".into(),
                ..initial.clone()
            },
            Status {
                settings: Settings {
                    shortcut: "f8".into(),
                    ..initial.settings.clone()
                },
                ..initial.clone()
            },
        ] {
            assert!(changed.settings_changed(&initial));
        }
    }
    #[test]
    fn stale_presses_are_dropped_but_releases_and_cancellation_always_flow() {
        assert!(!stale_activation(
            HotkeyState::Pressed,
            Duration::from_millis(20)
        ));
        assert!(stale_activation(
            HotkeyState::Pressed,
            Duration::from_secs(180)
        ));
        assert!(!stale_activation(
            HotkeyState::Released,
            Duration::from_secs(180)
        ));
        assert!(!stale_activation(
            HotkeyState::Cancelled,
            Duration::from_secs(180)
        ));
    }
    #[test]
    fn twenty_completed_gestures_do_not_become_twenty_recordings() {
        let mut backlog = std::collections::VecDeque::new();
        for _ in 0..20 {
            backlog.push_back(Control::Start(Mode::Dictation));
            backlog.push_back(Control::Stop(Mode::Dictation));
        }
        let mut starts = 0;
        while let Some(event) = backlog.pop_front() {
            if let Control::Start(mode) = event {
                starts += usize::from(!completed_gesture(mode, &backlog));
            }
        }
        assert_eq!(starts, 0);
        assert!(!completed_gesture(
            Mode::Dictation,
            &std::collections::VecDeque::from([Control::Stop(Mode::Command)])
        ));
        assert!(completed_gesture(
            Mode::Dictation,
            &std::collections::VecDeque::from([Control::AbortGesture(Mode::Dictation)])
        ));
    }
    #[test]
    fn command_chords_cancel_before_opening_the_microphone() {
        let now = Instant::now();
        let mut armed = Some((1, now + Duration::from_millis(150)));
        assert_eq!(
            take_armed_audio(&mut armed, 1, true, now + Duration::from_millis(100)),
            None
        );
        assert_eq!(
            take_armed_audio(&mut armed, 2, false, now + Duration::from_millis(160)),
            None
        );
        assert!(armed.is_none());
        // A genuine hold starts exactly once after disambiguation.
        armed = Some((3, now + Duration::from_millis(150)));
        assert_eq!(
            take_armed_audio(&mut armed, 3, true, now + Duration::from_millis(150)),
            Some(3)
        );
        assert_eq!(
            take_armed_audio(&mut armed, 3, true, now + Duration::from_secs(1)),
            None
        );
    }
    #[test]
    fn cancelled_modifier_taps_never_replay_as_microphone_starts() {
        let now = Instant::now();
        let mut armed = None;
        for id in 1..=20 {
            armed = Some((id, now + Duration::from_millis(150)));
            assert_eq!(
                take_armed_audio(&mut armed, id, false, now + Duration::from_secs(1)),
                None
            );
        }
        assert!(armed.is_none());
    }
    #[test]
    fn cold_model_and_terminal_feedback_do_not_block_recording() {
        for phase in ["loading", "idle", "success", "error", "speaking"] {
            assert!(!pipeline_busy(phase));
        }
        for phase in [
            "arming",
            "recording",
            "transcribing",
            "cleaning",
            "deciding",
            "delivering",
        ] {
            assert!(pipeline_busy(phase));
        }
    }
    #[test]
    fn hooks_are_off_during_permission_loss_capture_and_security_ui() {
        assert!(keyboard_hook_allowed(true, false, false));
        for args in [
            (false, false, false),
            (true, true, false),
            (true, false, true),
            (false, false, true),
        ] {
            assert!(!keyboard_hook_allowed(args.0, args.1, args.2));
        }
    }
    #[test]
    fn legacy_parakeet_settings_use_fixed_nemotron_without_losing_preferences() {
        let settings: Settings =
            serde_json::from_str(r#"{"model":"v3","shortcut":"cmd_right"}"#).unwrap();
        assert_eq!(settings.speech_model(), "nemotron");
        assert!(serde_json::to_value(&settings)
            .unwrap()
            .get("model")
            .is_none());
        assert!(!settings.s1_cleanup);
        assert_eq!(settings.language, "en_ru");
        assert!(settings.validate().is_ok());
    }
    #[cfg(target_os = "macos")]
    #[test]
    fn old_engine_selections_preserve_russian_shortcut_and_cleanup() {
        let settings: Settings = serde_json::from_value(serde_json::json!({
            "backend":"cactus", "action_model":"intern_decision", "shortcut":"cmd_right", "language":"ru", "s1_cleanup":true
        })).unwrap();
        assert_eq!(settings.speech_model(),"nemotron");
        assert_eq!(settings.language,"ru");
        assert!(settings.s1_cleanup && settings.validate().is_ok());
        assert!(serde_json::to_value(settings).unwrap().get("backend").is_none());
    }
    #[test]
    fn language_preferences_round_trip_and_do_not_enable_unsupported_russian() {
        for language in ["en_ru", "en", "ru"] {
            let settings = Settings {
                language: language.into(),
                ..Settings::default()
            };
            let restored: Settings =
                serde_json::from_str(&serde_json::to_string(&settings).unwrap()).unwrap();
            assert_eq!(restored.language, language);
            assert!(restored.validate().is_ok());
        }
        assert!(Settings {
            language: "sl".into(),
            ..Settings::default()
        }
        .validate()
        .is_err());
    }
    #[test]
    fn cleanup_toggle_never_routes_dictation_to_actions_or_cleans_commands() {
        let mut settings = Settings::default();
        assert_eq!(settings.dictation_mode(Mode::Dictation), Mode::Dictation);
        settings.s1_cleanup = true;
        assert_eq!(settings.dictation_mode(Mode::Dictation), Mode::Cleanup);
        assert_eq!(settings.dictation_mode(Mode::Command), Mode::Command);
        assert_eq!(settings.dictation_mode(Mode::Question), Mode::Question);
    }
    #[cfg(target_os = "macos")]
    #[test]
    fn either_option_is_reserved_for_actions() {
        for shortcut in ["alt+cmd_right", "alt_left+cmd_right", "alt_right+cmd_right"] {
            let settings = Settings {
                shortcut: shortcut.into(),
                ..Settings::default()
            };
            assert!(settings.validate().is_err());
        }
        let action: Hotkey = "alt+cmd_right".parse().unwrap();
        for shortcut in ["alt_left+cmd_right", "alt_right+cmd_right"] {
            let side: Hotkey = shortcut.parse().unwrap();
            assert!(action.modifiers.matches(side.modifiers));
        }
    }
    #[test]
    fn response_shortcut_does_not_overlap_dictation_or_mac_actions() {
        let dictation: Hotkey = "cmd_right".parse().unwrap();
        let action: Hotkey = "alt+cmd_right".parse().unwrap();
        let binding: Hotkey = chat::TOGGLE_SHORTCUT.parse().unwrap();
        assert!(binding.key.is_some());
        assert!(!dictation.modifiers.matches(binding.modifiers));
        assert!(!action.modifiers.matches(binding.modifiers));
        assert!(Settings {
            shortcut: chat::TOGGLE_SHORTCUT.into(),
            ..Settings::default()
        }
        .validate()
        .is_err());
    }
    #[test]
    fn new_chat_shortcut_preserves_custom_dictation() {
        for (shortcut, expected) in [
            ("cmd_right", chat::NEW_CHAT_SHORTCUT),
            ("ctrl+alt+cmd+n", chat::ALTERNATE_NEW_CHAT_SHORTCUT),
            (
                "ctrl+alt_right+cmd_right+n",
                chat::ALTERNATE_NEW_CHAT_SHORTCUT,
            ),
            ("ctrl+alt+shift+cmd+n", chat::NEW_CHAT_SHORTCUT),
        ] {
            let settings = Settings {
                shortcut: shortcut.into(),
                ..Settings::default()
            };
            let dictation = settings.validate().unwrap();
            assert_eq!(settings.new_chat_shortcut(), expected);
            let new_chat: Hotkey = expected.parse().unwrap();
            assert!(
                new_chat.key != dictation.key || !new_chat.modifiers.matches(dictation.modifiers)
            );
        }
    }

    #[test]
    fn capture_shortcuts_have_four_distinct_chords_and_preserve_custom_dictation() {
        for (shortcut, alternate) in [
            ("cmd_right", false),
            ("cmd_right+s", true),
            ("shift+cmd_right+s", true),
            ("ctrl+cmd+s", true),
            ("ctrl+shift+cmd+s", true),
            ("alt+cmd+s", false),
        ] {
            let settings = Settings {
                shortcut: shortcut.into(),
                ..Settings::default()
            };
            let dictation = settings.validate().unwrap();
            let entries = settings.capture_shortcuts().entries();
            let expected = if alternate {
                [
                    "alt+cmd+s",
                    "alt+shift+cmd+s",
                    "ctrl+alt+cmd+s",
                    "ctrl+alt+shift+cmd+s",
                ]
            } else {
                ["cmd+s", "shift+cmd+s", "ctrl+cmd+s", "ctrl+shift+cmd+s"]
            };
            assert_eq!(entries.map(|(key, _, _)| key), expected);
            for (i, (shortcut, _, _)) in entries.iter().enumerate() {
                let capture: Hotkey = shortcut.parse().unwrap();
                assert!(
                    capture.key != dictation.key || !capture.modifiers.matches(dictation.modifiers)
                );
                for (other, _, _) in &entries[..i] {
                    let other: Hotkey = other.parse().unwrap();
                    assert_eq!(capture.key, other.key);
                    assert!(!capture.modifiers.matches(other.modifiers));
                    assert!(!other.modifiers.matches(capture.modifiers));
                }
            }
        }
    }
    #[test]
    fn former_voice_shortcut_is_available_for_custom_dictation() {
        assert!(Settings { shortcut: "shift+cmd_right".into(), ..Settings::default() }.validate().is_ok());
    }
    #[test]
    fn settings_only_accept_supported_backends_and_real_shortcuts() {
        assert!(Settings::default().validate().is_ok());
        assert!(Settings {
            shortcut: "escape".into(),
            ..Settings::default()
        }
        .validate()
        .is_err());
        assert!(Settings {
            shortcut: "cmd_right".into(),
            ..Settings::default()
        }
        .validate()
        .is_ok());
    }
}
