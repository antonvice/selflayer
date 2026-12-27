//! Train is a view over a durable local queue. Opening the view never loads a model.
use base64::Engine;
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::io::Write;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use tauri::{AppHandle, Emitter, Manager, WebviewUrl, WebviewWindow, WebviewWindowBuilder};

pub fn show(app: &AppHandle) -> Result<(), String> {
    let window = match app.get_webview_window("train") {
        Some(w) => w,
        None => WebviewWindowBuilder::new(app, "train", WebviewUrl::App("train.html".into()))
            .title("Selflayer Train")
            .inner_size(1000., 740.)
            .min_inner_size(360., 355.)
            .prevent_overflow_with_margin(tauri::LogicalSize::new(24., 52.))
            .center()
            .build()
            .map_err(|e| e.to_string())?,
    };
    window
        .show()
        .and_then(|()| window.set_focus())
        .map_err(|e| e.to_string())
}

#[tauri::command]
pub async fn train_open(window: WebviewWindow) -> Result<(), String> {
    if window.label() != "models" {
        return Err("Open Train from Models or the Selflayer menu.".into());
    }
    show(window.app_handle())
}

#[derive(Deserialize, Serialize)]
#[serde(tag = "op", rename_all = "lowercase", deny_unknown_fields)]
pub enum Request {
    Status,
    Enqueue {
        steps: u8,
        rank: u8,
        recipe: Option<String>,
    },
    Template,
    Import {
        data: Value,
    },
    Cancel {
        id: u64,
    },
    Resume {
        id: u64,
    },
    Select {
        id: Option<u64>,
    },
    Predict {
        text: String,
        recipe: Option<String>,
    },
}

fn root(app: &AppHandle) -> Result<PathBuf, String> {
    app.try_state::<crate::RuntimeDirectory>()
        .map(|dir| dir.0.join("Training"))
        .ok_or_else(|| "Application data is unavailable.".into())
}

fn command(app: &AppHandle, root: &Path) -> Result<Command, String> {
    let packaged = app
        .path()
        .resource_dir()
        .map_err(|e| e.to_string())?
        .join("setup/training_queue.py");
    let script = if packaged.is_file() {
        packaged
    } else {
        PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../scripts/training_queue.py")
    };
    let mut cmd = Command::new(if cfg!(target_os = "macos") {
        "/usr/bin/python3"
    } else {
        "python3"
    });
    cmd.arg("-IB")
        .arg(script)
        .arg("--root")
        .arg(root)
        .arg("--python")
        .arg(if cfg!(target_os="macos") {"/usr/bin/python3"} else {"python3"});
    Ok(cmd)
}

pub fn set_busy(app: &AppHandle, busy: bool) {
    if let Ok(dir) = root(app) {
        if dir.is_dir() {
            let marker = dir.join("dictation.active");
            if busy {
                let _ = std::fs::write(marker, b"");
            } else {
                let _ = std::fs::remove_file(marker);
            }
        }
    }
}

pub fn recover(app: &AppHandle) {
    let Ok(directory) = root(app) else { return };
    if !directory.join("jobs.sqlite3").is_file() {
        return;
    }
    set_busy(app, false);
    if let Ok(mut cmd) = command(app, &directory) {
        std::thread::spawn(move || {
            let _ = cmd
                .arg("recover")
                .stdin(Stdio::null())
                .stdout(Stdio::null())
                .stderr(Stdio::null())
                .status();
        });
    }
}

#[tauri::command]
pub async fn train_request(window: WebviewWindow, request: Request) -> Result<Value, String> {
    if window.label() != "train" {
        return Err("This action belongs to the Train widget.".into());
    }
    if let Request::Import { ref data } = request {
        if data.to_string().len() > 256 * 1024 {
            return Err("Choose a recipe under 256 KiB.".into());
        }
    }
    if let Request::Predict { ref text, .. } = request {
        if text.trim().is_empty() || text.chars().count() > 4000 {
            return Err("Enter a short test utterance.".into());
        }
    }
    if matches!(request, Request::Enqueue { .. }) {
        mark_dictation(&window)?;
    }
    call_queue(
        window.app_handle(),
        "widget",
        serde_json::to_value(request).map_err(|e| e.to_string())?,
    )
    .await
}

fn mark_dictation(window: &WebviewWindow) -> Result<(), String> {
    let directory = root(window.app_handle())?;
    let mut builder = std::fs::DirBuilder::new();
    #[cfg(unix)]
    {
        use std::os::unix::fs::DirBuilderExt;
        builder.mode(0o700);
    }
    builder.recursive(true).create(directory).map_err(|e| e.to_string())?;
    let state = window.state::<crate::AppState>();
    let status = state.status.lock().unwrap_or_else(|e| e.into_inner());
    set_busy(
        window.app_handle(),
        !matches!(status.phase.as_str(), "idle" | "success" | "error"),
    );
    Ok(())
}

async fn call_queue(app: &AppHandle, mode: &'static str, request: Value) -> Result<Value, String> {
    let mut cmd = command(app, &root(app)?)?;
    tauri::async_runtime::spawn_blocking(move || {
        let mut child = cmd
            .arg(mode)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .spawn()
            .map_err(|e| e.to_string())?;
        let mut input = child.stdin.take().ok_or("Missing Train input.")?;
        let write = input.write_all(&serde_json::to_vec(&request).map_err(|e| e.to_string())?);
        drop(input);
        let out = child.wait_with_output().map_err(|e| e.to_string())?;
        write.map_err(|e| e.to_string())?;
        let result: Value = serde_json::from_slice(&out.stdout)
            .map_err(|_| "The training queue did not respond.")?;
        if !out.status.success() {
            return Err(result["error"]
                .as_str()
                .unwrap_or("Local training failed.")
                .to_owned());
        }
        Ok(result)
    })
    .await
    .map_err(|e| e.to_string())?
}

#[derive(Deserialize, Serialize)]
#[serde(tag = "op", rename_all = "lowercase", deny_unknown_fields)]
pub enum EngineRequest {
    Status,
    Catalog,
    Decision { text: String },
    Enqueue {
        spec: Value,
        #[serde(default)]
        import: bool,
    },
    Cancel {
        id: u64,
    },
    Restart {
        id: u64,
    },
    Try {
        id: u64,
        text: String,
    },
    Preview {
        id: u64,
    },
    Reveal {
        id: u64,
    },
}

/// Explicit media tools share the same durable queue as the Engine widget.
pub(crate) async fn generate_media(app:&AppHandle, kind:&str, prompt:&str, lyrics:&str) -> Result<u64,String> {
    if !matches!(kind,"image"|"video"|"music") { return Err("Choose image, video or music.".into()); }
    let value=call_queue(app,"engine",json!({"op":"enqueue","scope":"models",
        "spec":{"kind":kind,"prompt":prompt,"lyrics":lyrics}})).await?;
    value["queued"].as_u64().ok_or_else(||"Studio job was not acknowledged.".into())
}

#[tauri::command]
pub async fn studio_open(window: WebviewWindow) -> Result<(), String> {
    if !matches!(window.label(),"models"|"train"|"harness") { return Err("Open Engine first.".into()); }
    let ok=tokio::process::Command::new("/usr/bin/open").args(["-a","Unsloth"]).status().await.map_err(|e|e.to_string())?;
    if ok.success(){Ok(())}else{Err("Install or open Unsloth Studio on this Mac.".into())}
}

#[tauri::command]
pub async fn studio_train_request(window: WebviewWindow, mut request: Value) -> Result<Value, String> {
    if window.label() != "train" || !request.is_object() || request.to_string().len() > 256 * 1024 {
        return Err("Open the Train widget to use Studio.".into());
    }
    // A webview never supplies a filesystem path. Only the native picker can add one.
    if request.get("pickedFile").is_some() {
        return Err("Choose the file in the Mac file picker.".into());
    }
    if let Some(op @ ("document" | "upload")) = request["op"].as_str() {
        let extensions = if op == "document" {
            r#"{"pdf","txt","md","docx","epub","mobi","xlsx","pptx"}"#
        } else {
            r#"{"jsonl","json","csv","parquet","txt","md","pdf","docx"}"#
        };
        let script = format!("try\nreturn POSIX path of (choose file with prompt \"Choose training data for Unsloth Studio\" of type {extensions})\non error number -128\nreturn \"\"\nend try");
        let picked = tokio::process::Command::new("/usr/bin/osascript")
            .args(["-e", &script]).output().await.map_err(|e| e.to_string())?;
        if !picked.status.success() { return Err("The file picker could not open.".into()); }
        let path = String::from_utf8(picked.stdout).map_err(|_| "Invalid file name.")?;
        let path = path.trim_end_matches(['\r', '\n']);
        if path.is_empty() { return Ok(Value::Null); }
        request["pickedFile"] = json!(path);
    }
    if request["op"] == "start" {
        mark_dictation(&window)?;
        if root(window.app_handle())?.join("dictation.active").exists() {
            return Err("Finish dictating before starting training.".into());
        }
    }
    call_queue(window.app_handle(), "studio-train", request).await
}

#[tauri::command]
pub async fn model_hub_request(window: WebviewWindow, request: Value) -> Result<Value, String> {
    if window.label() != "models" || request.to_string().len() > 2048 {
        return Err("Open the model hub in Engine.".into());
    }
    call_queue(window.app_handle(), "hub", request).await
}

#[tauri::command]
pub async fn studio_select(window: WebviewWindow, model: String) -> Result<(),String> {
    if window.label()!="models" {return Err("Choose a model in Engine.".into());}
    call_queue(window.app_handle(),"hub",json!({"op":"selectable","model":model})).await?;
    window.state::<crate::chat::ChatState>().edit_config(|c| {
        c.runtime="studio".into();c.endpoint="http://127.0.0.1:8888/v1".into();c.model=model;
    })?;
    let _ = window.app_handle().emit_to("chat", "chat-config-changed", ());
    Ok(())
}

#[tauri::command]
pub async fn engine_request(
    window: WebviewWindow,
    request: EngineRequest,
) -> Result<Value, String> {
    let scope = window.label();
    let media_runs = scope == "harness" && matches!(&request,
        EngineRequest::Status | EngineRequest::Cancel { .. } | EngineRequest::Restart { .. } |
        EngineRequest::Preview { .. } | EngineRequest::Reveal { .. });
    if !matches!(scope, "models" | "train") && !media_runs {
        return Err("Open the Engine widget first.".into());
    }
    let app = window.app_handle();
    if let EngineRequest::Preview { id } | EngineRequest::Reveal { id } = request {
        let row = call_queue(
            app,
            "engine",
            json!({"op":"artifact","scope":scope,"id":id}),
        )
        .await?;
        let (file, mime) = match row["kind"].as_str() {
            Some("image") => ("image.png", "image/png"),
            Some("video") => ("video.mp4", "video/mp4"),
            Some("music") => ("music.wav", "audio/wav"),
            Some("llm") => ("studio-job.json", ""),
            _ => return Err("Unknown output format.".into()),
        };
        let path = root(app)?.join(id.to_string()).join(file);
        if matches!(request, EngineRequest::Reveal { .. }) {
            let opened = tokio::process::Command::new("/usr/bin/open")
                .arg("-R")
                .arg(path)
                .status()
                .await
                .map_err(|e| e.to_string())?;
            return if opened.success() {
                Ok(Value::Null)
            } else {
                Err("Finder could not reveal this output.".into())
            };
        }
        if mime.is_empty() {
            return Err("Use Try adapter to preview a language model.".into());
        }
        return tauri::async_runtime::spawn_blocking(move || {
            if path.metadata().map_err(|e| e.to_string())?.len() > 32 * 1024 * 1024 {
                return Err("This preview is too large. Open it in Finder.".into());
            }
            let bytes = std::fs::read(path).map_err(|e| e.to_string())?;
            let data = base64::engine::general_purpose::STANDARD.encode(bytes);
            Ok(json!({"url":format!("data:{mime};base64,{data}")}))
        })
        .await
        .map_err(|e| e.to_string())?;
    }
    let mut payload = serde_json::to_value(&request).map_err(|e| e.to_string())?;
    payload["scope"] = json!(scope);
    if let EngineRequest::Enqueue { spec, import } = request {
        let kind = spec["kind"].as_str().unwrap_or("");
        if !matches!(
            (scope, kind),
            ("train", "llm") | ("models", "image" | "video" | "music")
        ) || spec.to_string().len() > 32000
        {
            return Err("Choose a task in this widget.".into());
        }
        if import {
            if kind != "llm" {
                return Err("Only training takes a dataset.".into());
            }
            let pick = tokio::process::Command::new("/usr/bin/osascript").args(["-e",
                "try\nreturn POSIX path of (choose file with prompt \"Choose a JSONL training dataset\")\non error number -128\nreturn \"\"\nend try"
            ]).output().await.map_err(|e|e.to_string())?;
            if !pick.status.success() {
                return Err("Could not open the dataset picker.".into());
            }
            let path = String::from_utf8(pick.stdout).map_err(|_| "Invalid dataset path.")?;
            let path = path.trim_end_matches(['\r', '\n']);
            if path.is_empty() {
                return Ok(Value::Null);
            }
            payload["dataset"] = json!(path);
        }
        mark_dictation(&window)?;
    }
    call_queue(app, "engine", payload).await
}
