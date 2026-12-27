//! Explicitly opened project workspaces. Only a click on a known check starts a child process.
use crate::{chat, conversations::Archive};
use serde::Deserialize;
use serde_json::{json, Value};
use std::{
    os::unix::fs::PermissionsExt,
    path::{Path, PathBuf},
    process::Stdio,
    sync::{Arc, Mutex},
};
use tauri::{AppHandle, Manager, WebviewUrl, WebviewWindow, WebviewWindowBuilder};
use tokio::sync::Notify;

#[derive(Default)]
pub struct Jobs(Mutex<Option<(i64, Arc<Notify>)>>);

pub fn show(app: &AppHandle) -> Result<(), String> {
    let window = match app.get_webview_window("projects") {
        Some(w) => w,
        None => WebviewWindowBuilder::new(app, "projects", WebviewUrl::App("projects.html".into()))
            .title("Selflayer Projects")
            .inner_size(820., 690.)
            .min_inner_size(360., 375.)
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

pub fn init(app: &AppHandle) {
    app.manage(Jobs::default());
    if let Err(error) = app.state::<chat::ChatState>().archive.recover_checks() {
        crate::diagnostic(app, &error);
    }
}

#[derive(Deserialize)]
#[serde(tag = "op", rename_all = "snake_case", deny_unknown_fields)]
pub enum Request {
    List,
    Inspect {
        id: i64,
    },
    Create {
        folder: String,
        #[serde(default)]
        create_missing: bool,
        name: String,
        brief: String,
    },
    Save {
        id: i64,
        brief: String,
    },
    Instructions {
        id: i64,
        revision: i64,
        text: String,
    },
    UndoInstructions {
        id: i64,
        revision: i64,
    },
    AddTask {
        id: i64,
        text: String,
    },
    Mark {
        id: i64,
        task: i64,
        done: bool,
    },
    Chat {
        id: i64,
    },
    Run {
        id: i64,
        kind: String,
    },
    Cancel {
        check: i64,
    },
}

struct Recipe {
    kind: &'static str,
    label: &'static str,
    calls: Vec<Vec<String>>,
}

fn executable(name: &str, root: &Path) -> Option<String> {
    let mut dirs = vec![
        PathBuf::from("/opt/homebrew/bin"),
        "/usr/local/bin".into(),
        "/usr/bin".into(),
    ];
    if let Some(home) = std::env::var_os("HOME") {
        dirs.insert(0, PathBuf::from(home).join(".cargo/bin"));
    }
    if name == "python3" {
        dirs.insert(0, root.join(".venv/bin"));
    }
    let path = dirs.into_iter().map(|d| d.join(name)).find(|p| {
        p.metadata()
            .is_ok_and(|m| m.is_file() && m.permissions().mode() & 0o111 != 0)
    })?;
    Some(path.to_string_lossy().into_owned())
}

fn recipes(root: &Path) -> Vec<Recipe> {
    let mut items = Vec::new();
    if !root.is_dir() {
        return items;
    }
    if root.ancestors().any(|p| p.join(".git").exists()) {
        if let Some(git) = executable("git", root) {
            let work = vec![
                git,
                "diff".into(),
                "--check".into(),
                "--no-ext-diff".into(),
                "--no-textconv".into(),
            ];
            let mut staged = work.clone();
            staged.push("--cached".into());
            items.push(Recipe {
                kind: "diff",
                label: "git diff --check (working tree and staged)",
                calls: vec![work, staged],
            });
        }
    }
    let npm = root.join("package.json");
    let has_npm_test = npm.metadata().is_ok_and(|s| s.len() <= 1_048_576)
        && std::fs::read(npm)
            .ok()
            .and_then(|s| serde_json::from_slice::<Value>(&s).ok())
            .is_some_and(|m| {
                m["scripts"]["test"]
                    .as_str()
                    .is_some_and(|s| !s.trim().is_empty())
            });
    let discovered: Vec<(&str, &str, &str, &[&str], bool)> = vec![
        (
            "cargo",
            "cargo test",
            "cargo",
            &["test"],
            root.join("Cargo.toml").is_file(),
        ),
        ("npm", "npm test", "npm", &["test"], has_npm_test),
        (
            "swift",
            "swift test",
            "swift",
            &["test"],
            root.join("Package.swift").is_file(),
        ),
        (
            "python",
            "python3 -m unittest discover -s tests",
            "python3",
            &["-m", "unittest", "discover", "-s", "tests"],
            root.join("tests")
                .read_dir()
                .ok()
                .is_some_and(|mut entries| {
                    entries.any(|e| {
                        e.ok().is_some_and(|f| {
                            f.file_name()
                                .to_str()
                                .is_some_and(|n| n.starts_with("test") && n.ends_with(".py"))
                        })
                    })
                }),
        ),
    ];
    for (kind, label, bin, args, present) in discovered {
        if present {
            if let Some(exe) = executable(bin, root) {
                let mut call = vec![exe];
                call.extend(args.iter().map(|s| s.to_string()));
                items.push(Recipe {
                    kind,
                    label,
                    calls: vec![call],
                });
            }
        }
    }
    items
}

fn detail(archive: &Archive, id: i64) -> Result<Value, String> {
    let mut value = archive.project(id)?;
    let path = PathBuf::from(value["folder"].as_str().ok_or("Missing project folder.")?);
    value["available"] = json!(recipes(&path)
        .into_iter()
        .map(|r| json!({"kind":r.kind,"label":r.label}))
        .collect::<Vec<_>>());
    value["onDisk"] = json!(path.is_dir());
    Ok(value)
}

async fn verify(
    script: PathBuf,
    folder: PathBuf,
    calls: Vec<Vec<String>>,
    cancel: Arc<Notify>,
) -> Result<Value, String> {
    let mut path = vec![
        PathBuf::from("/opt/homebrew/bin"),
        "/usr/local/bin".into(),
        "/usr/bin".into(),
        "/bin".into(),
    ];
    if let Some(current) = std::env::var_os("PATH") {
        path.extend(std::env::split_paths(&current));
    }
    let mut child = tokio::process::Command::new("/usr/bin/python3")
        .arg("-IB")
        .arg(script)
        .arg(folder)
        .arg(serde_json::to_string(&calls).map_err(|e| e.to_string())?)
        .env(
            "PATH",
            std::env::join_paths(path).map_err(|e| e.to_string())?,
        )
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
        .map_err(|e| e.to_string())?;
    // The helper owns the test process group. It stops that entire group if this pipe closes.
    let parent = child.stdin.take();
    let wait = child.wait_with_output();
    tokio::pin!(wait);
    let output = tokio::select! {
        result=&mut wait=>result,
        _=cancel.notified()=>{drop(parent);wait.await}
    }
    .map_err(|e| e.to_string())?;
    if !output.status.success() {
        return Err("The project check runner exited unexpectedly.".into());
    }
    serde_json::from_slice(&output.stdout).map_err(|e| e.to_string())
}

fn start(app: &AppHandle, archive: Arc<Archive>, id: i64, kind: &str) -> Result<(), String> {
    let value = archive.project(id)?;
    let folder = PathBuf::from(value["folder"].as_str().ok_or("Missing project folder.")?);
    let recipe = recipes(&folder)
        .into_iter()
        .find(|r| r.kind == kind)
        .ok_or("This check is unavailable for the project.")?;
    let packaged = app
        .path()
        .resource_dir()
        .map_err(|e| e.to_string())?
        .join("setup/project_check.py");
    let script = if packaged.is_file() {
        packaged
    } else {
        PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../scripts/project_check.py")
    };
    let jobs = app.state::<Jobs>();
    let mut active = jobs.0.lock().unwrap_or_else(|e| e.into_inner());
    if active.is_some() {
        return Err("Another project check is running.".into());
    }
    let check = archive.start_check(id, recipe.label)?;
    let signal = Arc::new(Notify::new());
    *active = Some((check, signal.clone()));
    let app = app.clone();
    tauri::async_runtime::spawn(async move {
        let result = verify(script, folder, recipe.calls, signal).await;
        let (status, detail) = match &result {
            Ok(v) => (
                v["state"].as_str().unwrap_or("failed"),
                v["detail"].as_str().unwrap_or(""),
            ),
            Err(e) => ("failed", e.as_str()),
        };
        if let Err(e) = archive.finish_check(check, status, detail) {
            crate::diagnostic(&app, &e);
        }
        app.state::<Jobs>()
            .0
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .take();
        use tauri::Emitter;
        let _ = app.emit_to("projects", "project-check-finished", id);
    });
    Ok(())
}

#[tauri::command]
pub async fn project_request(window: WebviewWindow, request: Request) -> Result<Value, String> {
    if window.label() != "projects" {
        return Err("Open Projects in Selflayer.".into());
    }
    let app = window.app_handle();
    let archive = app.state::<chat::ChatState>().archive.clone();
    let id = match request {
        Request::List => return archive.project_list().map(Value::Array),
        Request::Inspect { id } => id,
        Request::Create {
            folder,
            name,
            brief,
            create_missing,
        } => archive.create_project(&folder, &name, &brief, create_missing)?,
        Request::Save { id, brief } => {
            archive.project_brief(id, &brief)?;
            id
        }
        Request::Instructions { id, revision, text } => {
            archive.project_instructions(id, revision, Some(&text))?;
            id
        }
        Request::UndoInstructions { id, revision } => {
            archive.project_instructions(id, revision, None)?;
            id
        }
        Request::AddTask { id, text } => {
            archive.project_task(id, &text)?;
            id
        }
        Request::Mark { id, task, done } => {
            archive.project_mark(id, task, done)?;
            id
        }
        Request::Chat { id } => {
            let chat = archive.project_conversation(id)?;
            chat::switch_conversation(app, Some(chat))?;
            window.hide().map_err(|e| e.to_string())?;
            return Ok(Value::Null);
        }
        Request::Run { id, kind } => {
            if !chat::workbench::tools(app)?.cli { return Err("Enable Project CLI in Harness to run checks.".into()); }
            start(app, archive.clone(), id, &kind)?;
            id
        }
        Request::Cancel { check } => {
            let jobs = app.state::<Jobs>();
            let active = jobs.0.lock().unwrap_or_else(|e| e.into_inner());
            if let Some((_, signal)) = active.as_ref().filter(|(id, _)| *id == check) {
                signal.notify_one();
            }
            return Ok(Value::Null);
        }
    };
    detail(&archive, id)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn nonexecutable_virtualenv_does_not_hide_the_system_python() {
        let dir = tempfile::tempdir().unwrap();
        let bin = dir.path().join(".venv/bin");
        std::fs::create_dir_all(&bin).unwrap();
        let python = bin.join("python3");
        std::fs::write(&python, "fixture").unwrap();
        std::fs::set_permissions(&python, std::fs::Permissions::from_mode(0o600)).unwrap();
        assert_ne!(
            PathBuf::from(executable("python3", dir.path()).unwrap()),
            python
        );
        std::fs::set_permissions(&python, std::fs::Permissions::from_mode(0o700)).unwrap();
        assert_eq!(
            PathBuf::from(executable("python3", dir.path()).unwrap()),
            python
        );
    }
    #[tokio::test]
    async fn project_runs_real_failing_then_passing_tests_and_saves_both_receipts() {
        let dir = tempfile::tempdir().unwrap();
        let root = dir.path().join("sample");
        let tests = root.join("tests");
        std::fs::create_dir_all(&tests).unwrap();
        let file = tests.join("test_site.py");
        std::fs::write(&file,"import unittest\nclass Site(unittest.TestCase):\n def test_head(self): self.assertEqual(2, 4)\n").unwrap();
        let archive = Archive::new(dir.path().join("history"));
        let id = archive
            .create_project(root.to_str().unwrap(), "Demo", "Render a title.", false)
            .unwrap();
        let script = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../scripts/project_check.py");
        for expected in ["failed", "passed"] {
            if expected == "passed" {
                std::fs::write(&file,"import unittest\nclass Site(unittest.TestCase):\n def test_head(self): self.assertTrue(True)\n").unwrap();
            }
            let recipe = recipes(&root)
                .into_iter()
                .find(|r| r.kind == "python")
                .unwrap();
            let check = archive.start_check(id, recipe.label).unwrap();
            let result = verify(
                script.clone(),
                root.clone(),
                recipe.calls,
                Arc::new(Notify::new()),
            )
            .await
            .unwrap();
            assert_eq!(result["state"], expected);
            archive
                .finish_check(check, expected, result["detail"].as_str().unwrap())
                .unwrap();
        }
        let result = detail(&archive, id).unwrap();
        assert_eq!(result["checks"][0]["state"], "passed");
        assert_eq!(result["checks"][1]["state"], "failed");
        assert!(result["checks"][0]["detail"]
            .as_str()
            .unwrap()
            .contains("Ran 1 test"));
        assert!(result["checks"][1]["detail"]
            .as_str()
            .unwrap()
            .contains("AssertionError"));
    }
}
