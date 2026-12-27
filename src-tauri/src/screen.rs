use crate::chat::ChatState;
use handy_keys::Hotkey;
use serde::{Deserialize, Serialize};
use tauri::Manager;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum CaptureMode {
    Answer,
    Voice,
}

#[derive(Clone, Copy, Debug)]
pub enum CaptureArea {
    Region,
    FullScreen,
}

#[derive(Clone, Copy, Debug, PartialEq, Serialize)]
pub struct CaptureShortcuts {
    answer: &'static str,
    voice: &'static str,
    full_answer: &'static str,
    full_voice: &'static str,
}
impl Default for CaptureShortcuts {
    fn default() -> Self {
        Self {
            answer: "cmd+s",
            voice: "shift+cmd+s",
            full_answer: "ctrl+cmd+s",
            full_voice: "ctrl+shift+cmd+s",
        }
    }
}
impl CaptureShortcuts {
    pub fn for_dictation(dictation: Option<Hotkey>) -> Self {
        let defaults = Self::default();
        let collision = dictation.is_some_and(|dictation| {
            defaults.entries().iter().any(|(shortcut, _, _)| {
                let capture: Hotkey = shortcut.parse().expect("screenshot shortcut");
                capture.key == dictation.key && capture.modifiers.matches(dictation.modifiers)
            })
        });
        // Keep the four shortcuts related without replacing a custom dictation shortcut.
        if collision {
            Self {
                answer: "alt+cmd+s",
                voice: "alt+shift+cmd+s",
                full_answer: "ctrl+alt+cmd+s",
                full_voice: "ctrl+alt+shift+cmd+s",
            }
        } else {
            defaults
        }
    }

    pub fn entries(self) -> [(&'static str, CaptureMode, CaptureArea); 4] {
        [
            (self.answer, CaptureMode::Answer, CaptureArea::Region),
            (self.voice, CaptureMode::Voice, CaptureArea::Region),
            (
                self.full_answer,
                CaptureMode::Answer,
                CaptureArea::FullScreen,
            ),
            (self.full_voice, CaptureMode::Voice, CaptureArea::FullScreen),
        ]
    }
}

#[derive(Deserialize, Serialize)]
pub struct Capture {
    pub text: String,
    pub thumbnail: String,
    pub image: String,
    pub width: u32,
    pub height: u32,
}

#[derive(Serialize)]
pub struct CaptureOutcome {
    pub(crate) image: Option<Capture>,
    pub(crate) error: Option<String>,
}

// Native capture does not depend on a visible, initialized webview. Keep its
// result until the response is ready to consume it, exactly once.
pub fn request(app: &tauri::AppHandle, mode: CaptureMode, area: CaptureArea) -> Result<(), String> {
    let window = app
        .get_webview_window("chat")
        .ok_or("Response unavailable")?;
    let state = app.state::<ChatState>();
    let Some(cancel) = state
        .inputs
        .lock()
        .unwrap_or_else(|e| e.into_inner())
        .begin_capture(mode)
    else {
        crate::diagnostic(app, "screenshot duplicate request ignored");
        return Ok(());
    };
    crate::diagnostic(
        app,
        &format!("screenshot requested mode={mode:?} area={area:?}"),
    );
    crate::chat::inputs_changed(app);
    let was_visible = window.is_visible().unwrap_or(false);
    let app = app.clone();
    tauri::async_runtime::spawn(async move {
        let state = app.state::<ChatState>();
        let result = tokio::select! {
            biased;
            _ = cancel.notified() => return,
            result = async {
                window.hide().map_err(|_| "Could not hide the response for capture. Try again.")?;
                capture(&app, area).await
            } => result,
        };
        match &result {
            Ok(image) => {
                crate::diagnostic(
                    &app,
                    &format!(
                        "screenshot prepared mode={mode:?} area={area:?} width={} height={}",
                        image.width, image.height
                    ),
                );
            }
            Err(error) => {
                crate::diagnostic(&app, &format!("screenshot failed: {error}"));
            }
        };
        let presentation = state
            .inputs
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .complete_picker(&cancel, result, was_visible);
        if let Some(show) = presentation {
            if show {
                crate::chat::show_inactive(&app, "capture");
            }
            crate::chat::inputs_changed(&app);
        }
    });
    Ok(())
}

#[tauri::command]
pub fn chat_capture(window: tauri::WebviewWindow) -> Result<(), String> {
    if window.label() != "chat" {
        return Err("Open the response to take a screenshot".into());
    }
    request(
        window.app_handle(),
        CaptureMode::Answer,
        CaptureArea::Region,
    )
}

#[cfg(target_os = "macos")]
async fn capture(app: &tauri::AppHandle, area: CaptureArea) -> Result<Capture, String> {
    use std::{process::Stdio, time::Duration};
    use tokio::process::Command;
    let directory = tempfile::tempdir().map_err(|_| "Could not prepare screenshot")?;
    let path = directory.path().join("capture.png");
    let selection = match area {
        CaptureArea::Region => ["-i", "-s"],
        CaptureArea::FullScreen => ["-m", "-T0"],
    };
    // Allow the response panel to hide before capturing or entering the picker.
    tokio::time::sleep(Duration::from_millis(120)).await;
    let status = tokio::time::timeout(
        Duration::from_secs(120),
        Command::new("/usr/sbin/screencapture")
            .args(selection)
            .args(["-x", "-t", "png"])
            .arg(&path)
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .kill_on_drop(true)
            .status(),
    )
    .await
    .map_err(|_| "Screenshot timed out")?
    .map_err(|_| "Could not start screenshot capture")?;
    crate::diagnostic(
        app,
        &format!(
            "screenshot capture exit={:?} image={}",
            status.code(),
            path.exists()
        ),
    );
    if !status.success() || !path.exists() {
        return Err(match area {
            CaptureArea::Region => "Screenshot cancelled. If capture is blocked, allow Selflayer in macOS Screen Recording settings.",
            CaptureArea::FullScreen => "Screen capture failed. Check Selflayer’s Screen Recording access in macOS Settings.",
        }.into());
    }
    if std::fs::metadata(&path).map_or(true, |m| m.len() > 40_000_000) {
        return Err("Select a smaller screenshot region".into());
    }
    prepare(&path).await
}

#[cfg(target_os = "macos")]
pub async fn prepare(path: &std::path::Path) -> Result<Capture, String> {
    use std::{process::Stdio, time::Duration};
    use tokio::process::Command;
    let bundled = std::env::current_exe()
        .unwrap_or_default()
        .with_file_name("whisperpunk-screen");
    let helper = if bundled.exists() {
        bundled
    } else {
        std::path::PathBuf::from(env!("CARGO_MANIFEST_DIR"))
            .join("../native/.build/release/WhisperpunkScreen")
    };
    let output = tokio::time::timeout(
        Duration::from_secs(20),
        Command::new(helper)
            .arg(path)
            .stdin(Stdio::null())
            .stderr(Stdio::null())
            .kill_on_drop(true)
            .output(),
    )
    .await
    .map_err(|_| "Screenshot preparation timed out")?
    .map_err(|_| "Could not prepare screenshot")?;
    if !output.status.success() || output.stdout.len() > 8_000_000 {
        return Err("Could not prepare screenshot. Try a smaller region.".into());
    }
    let result: Capture =
        serde_json::from_slice(&output.stdout).map_err(|_| "Invalid screenshot result")?;
    crate::chat::validate_image(&result.image)?;
    Ok(result)
}
#[cfg(not(target_os = "macos"))]
async fn capture(_: &tauri::AppHandle, _: CaptureArea) -> Result<Capture, String> {
    Err("Screenshots are currently available on macOS".into())
}
#[cfg(not(target_os = "macos"))]
pub async fn prepare(_: &std::path::Path) -> Result<Capture, String> {
    Err("Screenshot preparation requires macOS".into())
}
