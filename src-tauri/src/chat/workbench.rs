//! Commands for the local Harness and Engine windows.
use super::ChatState;
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::{
    io::Write,
    path::{Path, PathBuf},
    sync::Mutex,
    time::Duration,
};
use tauri::{AppHandle, Manager, WebviewUrl, WebviewWindow, WebviewWindowBuilder};

static WRITER: Mutex<()> = Mutex::new(());
static CATALOG_WRITER: tokio::sync::Mutex<()> = tokio::sync::Mutex::const_new(());
const DEFAULT_SOUL: &str = "You are Selfie, Selflayer’s assistant. Be warm, curious and concise. Answer in the user’s language.";
#[derive(Clone, Serialize, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub struct Tools {
    pub gmail: bool,
    pub web: bool,
    pub cli: bool,
    pub search: Search,
}
#[derive(Clone, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Search {
    Duckduckgo,
    Google,
}
impl Default for Tools {
    fn default() -> Self {
        Self {
            gmail: true,
            web: false,
            cli: true,
            search: Search::Duckduckgo,
        }
    }
}
fn directory(app: &AppHandle) -> Result<PathBuf, String> {
    app.path()
        .app_data_dir()
        .map(|p| p.join("Harness"))
        .map_err(|e| e.to_string())
}
fn read(path: &Path) -> Result<Option<String>, String> {
    match std::fs::read_to_string(path) {
        Ok(s) => Ok(Some(s)),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(None),
        Err(e) => Err(e.to_string()),
    }
}
fn write(path: &Path, text: &str) -> Result<(), String> {
    let dir = path.parent().ok_or("Missing harness directory")?;
    std::fs::create_dir_all(dir).map_err(|e| e.to_string())?;
    let mut file = tempfile::NamedTempFile::new_in(dir).map_err(|e| e.to_string())?;
    file.write_all(text.as_bytes())
        .and_then(|_| file.as_file().sync_all())
        .map_err(|e| e.to_string())?;
    file.persist(path).map_err(|e| e.to_string())?;
    Ok(())
}
pub fn tools(app: &AppHandle) -> Result<Tools, String> {
    match read(&directory(app)?.join("config.json"))? {
        Some(raw) => {
            serde_json::from_str(&raw).map_err(|_| "Harness config.json is invalid.".into())
        }
        None => Ok(Tools::default()),
    }
}
pub fn soul(app: &AppHandle) -> Result<String, String> {
    let path = hermes_soul_path(app)?;
    if path.exists() {
        return Ok(chat_personality(&read_hermes_soul(&path)?.unwrap_or_default()));
    }
    // Preserve existing installations that have never configured Hermes.
    Ok(read(&directory(app)?.join("SOUL.md"))?.unwrap_or_else(|| DEFAULT_SOUL.into()))
}

// Hosted chat providers need voice guidance, not a profile's network or settlement metadata.
fn chat_personality(source: &str) -> String {
    let normalized = source.replace("\r\n", "\n");
    let text = normalized.trim_start_matches('\u{feff}').trim();
    let (directions, profile) = text.strip_prefix("## Response instructions\n")
        .and_then(|rest| rest.rsplit_once("\n\n---\n\n")).unwrap_or(("", text));
    let body = profile.lines().skip_while(|line| {
        let s = line.trim();
        s.is_empty() || s.starts_with('#') || s.eq_ignore_ascii_case("```json") || s == "```"
    }).collect::<Vec<_>>().join("\n");
    if !body.trim_start().starts_with('{') {
        return if text.is_empty() { DEFAULT_SOUL.into() } else { text.into() };
    }
    let mut parts = vec![directions.trim().to_owned()];
    // A JSON stream also accepts the editor's fenced document with trailing Markdown.
    if let Some(Ok(value)) = serde_json::Deserializer::from_str(&body).into_iter::<Value>().next() {
        for (label, path) in [
            ("Name","/identity/names/first"),("Nickname","/identity/names/nickname"),
            ("Nickname","/identity/nickname"),("Writing style","/linguistics/text_style"),
            ("Phrasing","/linguistics/syntax"),("Conversation style","/linguistics/interaction"),
            ("Temperament","/psychology/traits/temperament"),("Mood","/psychology/emotional_profile/base_mood")
        ] {
            if let Some(value) = value.pointer(path) {
                let detail = value.as_str().map(str::to_owned).unwrap_or_else(|| value.to_string());
                parts.push(format!("{label}: {detail}"));
            }
        }
    }
    parts.retain(|part| !part.is_empty());
    if parts.is_empty() { DEFAULT_SOUL.into() } else { parts.join("\n") }
}
// The Telegram bridge uses the default Hermes profile. Only its identity document
// is exposed here; the webview cannot supply a path.
fn hermes_soul_path(app: &AppHandle) -> Result<PathBuf, String> {
    app.path().home_dir().map(|home| home.join(".hermes/SOUL.md")).map_err(|e| e.to_string())
}

fn read_hermes_soul(path: &Path) -> Result<Option<String>, String> {
    if !path.parent().is_some_and(Path::is_dir) {
        return Err("Hermes’s default profile is unavailable.".into());
    }
    match std::fs::symlink_metadata(path) {
        Ok(meta) if !meta.is_file() => return Err("Hermes SOUL.md must be a regular file.".into()),
        Err(e) if e.kind() != std::io::ErrorKind::NotFound => return Err(e.to_string()),
        _ => {}
    }
    read(path)
}

fn save_hermes_soul(path: &Path, before: Option<&str>, text: &str) -> Result<(), String> {
    let _guard = WRITER.lock().unwrap_or_else(|e| e.into_inner());
    if read_hermes_soul(path)?.as_deref() != before {
        return Err("Hermes SOUL.md changed on disk. Copy any edits you want to keep, then reload.".into());
    }
    if Some(text) == before { return Ok(()); }
    let mut stage = tempfile::NamedTempFile::new_in(path.parent().ok_or("Missing Hermes profile")?)
        .map_err(|e| e.to_string())?;
    if before.is_some() {
        let mode = std::fs::metadata(path).map_err(|e| e.to_string())?.permissions();
        stage.as_file().set_permissions(mode).map_err(|e| e.to_string())?;
    }
    stage.write_all(text.as_bytes()).and_then(|_| stage.as_file().sync_all()).map_err(|e| e.to_string())?;
    stage.persist(path).map_err(|e| e.to_string())?;
    Ok(())
}

pub fn show(app: &AppHandle) -> Result<(), String> {
    let w = match app.get_webview_window("harness") {
        Some(w) => w,
        None => WebviewWindowBuilder::new(app, "harness", WebviewUrl::App("harness.html".into()))
            .title("Selflayer Harness")
            .inner_size(680., 600.)
            .min_inner_size(350., 300.)
            .prevent_overflow_with_margin(tauri::LogicalSize::new(24., 52.))
            .center()
            .build()
            .map_err(|e| e.to_string())?,
    };
    w.show()
        .and_then(|_| w.set_focus())
        .map_err(|e| e.to_string())
}
pub async fn local_answer(
    state: &ChatState,
    instruction: &str,
    content: Value,
    schema: Option<Value>,
    tokens: u32,
) -> Result<String, String> {
    let _lock = state
        .measuring
        .try_lock()
        .map_err(|_| "Another local model task is running.")?;
    let mut body = json!({"model":super::STUDIO_COMPACT,"temperature":0,"max_tokens":tokens,"stream":false,
      "chat_template_kwargs":{"enable_thinking":false},"messages":[{"role":"system","content":instruction},{"role":"user","content":content}]});
    if let Some(s) = schema {
        body["response_format"] = json!({"type":"json_schema","json_schema":{"name":"proposal","strict":true,"schema":s}});
    }
    let result: Value = super::studio_post().await?
        .json(&body)
        .timeout(Duration::from_secs(90))
        .send()
        .await
        .map_err(|_| "Local model request interrupted.")?
        .error_for_status()
        .map_err(|_| "The local engine rejected the request.")?
        .json()
        .await
        .map_err(|_| "Invalid model response.")?;
    let choice = &result["choices"][0];
    if choice["finish_reason"] == "length" {
        return Err("The local answer was cut short. Try a shorter request.".into());
    }
    choice["message"]["content"]
        .as_str()
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .map(str::to_owned)
        .ok_or("The local model returned an empty answer.".into())
}
#[derive(Deserialize)]
#[serde(tag = "op", rename_all = "snake_case", deny_unknown_fields)]
pub enum Command {
    Status,
    Hermes { action: HermesAction, change: Option<CatalogChange>, edit: Option<CatalogEdit> },
    Generate { kind:String, prompt:String, #[serde(default)] lyrics:String },
    Tools {
        settings: Tools,
    },
    ReadSoul,
    Mail {
        query: String,
    },
    SaveSoul {
        before: Option<String>,
        text: String,
    },
    Web {
        query: String,
    },
}
#[derive(Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum HermesAction { Status, Connect, Disconnect, Tools, Skills }

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct CatalogChange { name: String, enabled: bool }

#[derive(Deserialize, Serialize)]
#[serde(tag = "op", rename_all = "snake_case", deny_unknown_fields)]
pub enum CatalogEdit {
    ReadSkill { name: String },
    CreateSkill { name: String, content: String },
    SaveSkill { name: String, content: String, revision: String },
    InstallSkill { url: String },
    ToolSetup { name: String },
    SaveSetup { name: String, provider: String, fields: std::collections::BTreeMap<String, String>, capability: Option<String> },
    RunSetup { name: String, provider: String },
}

#[tauri::command]
pub async fn harness_request(window: WebviewWindow, command: Command) -> Result<Value, String> {
    if window.label() != "harness" {
        return Err("Open Harness first.".into());
    }
    let app = window.app_handle();
    match command {
        Command::Hermes { action, change, edit } => {
            let (script, verb) = match action {
                HermesAction::Tools => ("hermes_catalog.py", "tools"),
                HermesAction::Skills => ("hermes_catalog.py", "skills"),
                HermesAction::Status => ("hermes_memory.py", "status"),
                HermesAction::Connect => ("hermes_memory.py", "connect"),
                HermesAction::Disconnect => ("hermes_memory.py", "disconnect"),
            };
            let helper = app.path().resource_dir().map_err(|e| e.to_string())?.join("setup").join(script);
            let mut process = tokio::process::Command::new("/usr/bin/python3");
            process.arg("-B").arg(helper).arg(verb).kill_on_drop(true);
            let _catalog_lock = if change.is_some() || edit.is_some() { Some(CATALOG_WRITER.lock().await) } else { None };
            if let Some(edit) = edit {
                if script != "hermes_catalog.py" || change.is_some() {
                    return Err("Invalid catalog action.".into());
                }
                let payload = serde_json::to_vec(&edit).map_err(|e| e.to_string())?;
                if payload.len() > 512 * 1024 { return Err("Catalog request exceeds 512 KiB.".into()); }
                use std::process::Stdio;
                use tokio::io::AsyncWriteExt;
                process.arg("--edit").stdin(Stdio::piped()).stdout(Stdio::piped()).stderr(Stdio::null());
                return tokio::time::timeout(Duration::from_secs(180), async {
                    let mut child = process.spawn().map_err(|e| e.to_string())?;
                    let mut input = child.stdin.take().ok_or("Could not open Hermes input.")?;
                    input.write_all(&payload).await.map_err(|_| "Hermes did not accept the request.")?;
                    drop(input);
                    let output = child.wait_with_output().await.map_err(|e| e.to_string())?;
                    let result: Value = serde_json::from_slice(&output.stdout).map_err(|_| "Hermes did not return a result.")?;
                    if !output.status.success() { return Err(result["error"].as_str().unwrap_or("Hermes request failed.").into()); }
                    Ok(result)
                }).await.map_err(|_| "Hermes timed out. Refresh to check the result.")?;
            }
            if let Some(change) = change {
                if script != "hermes_catalog.py" || change.name.is_empty() || change.name.len() > 512 {
                    return Err("Unknown Hermes catalog entry.".into());
                }
                process.arg(if change.enabled { "enable" } else { "disable" }).arg(change.name);
            }
            let output = tokio::time::timeout(Duration::from_secs(100), process.output())
                .await.map_err(|_| "Hermes did not respond in time.")?.map_err(|e| e.to_string())?;
            if !output.status.success() {
                return Err(String::from_utf8_lossy(&output.stderr).trim().to_owned());
            }
            serde_json::from_slice(&output.stdout).map_err(|e| e.to_string())
        }
        Command::Generate {kind,prompt,lyrics} => Ok(json!({"job":crate::training::generate_media(app,&kind,&prompt,&lyrics).await?})),
        Command::Status => Ok(json!({"tools":tools(app)?})),
        Command::Tools { settings } => {
            let _g = WRITER.lock().unwrap_or_else(|e| e.into_inner());
            write(
                &directory(app)?.join("config.json"),
                &serde_json::to_string_pretty(&settings).map_err(|e| e.to_string())?,
            )?;
            Ok(json!(settings))
        }
        Command::Mail { query } => {
            if !tools(app)?.gmail {
                return Err("Enable Gmail index first.".into());
            }
            let query = query.trim().to_owned();
            if query.is_empty() || query.len() > 200 {
                return Err("Enter a short mail search.".into());
            }
            let path =
                PathBuf::from(std::env::var_os("HOME").ok_or("Home directory unavailable.")?)
                    .join(".hermes/leann/corpus.sqlite");
            tauri::async_runtime::spawn_blocking(move||{
                let db=rusqlite::Connection::open_with_flags(path,rusqlite::OpenFlags::SQLITE_OPEN_READ_ONLY)
                    .map_err(|_|"The local Gmail index is offline.")?;
                let mut stmt=db.prepare("WITH recent AS (SELECT source FROM documents WHERE source GLOB 'gmail:*' ORDER BY rowid DESC LIMIT 300)
                    SELECT substr(c.text,1,1200) FROM recent JOIN chunks c ON c.source=recent.source
                    WHERE json_extract(c.metadata,'$.offset')=0 AND instr(lower(substr(c.text,1,1600)),lower(?1))>0 LIMIT 8")
                    .map_err(|_|"The Gmail index is unavailable.")?;
                let matches=stmt.query_map([query],|r|r.get::<_,String>(0)).map_err(|_|"Mail search failed.")?;
                let mut rows=Vec::new();
                for doc in matches {let text=doc.map_err(|_|"Mail search failed.")?;
                    rows.push(text.lines().find_map(|l|l.strip_prefix("Subject:")).unwrap_or("Message").trim().chars().take(150).collect::<String>());
                }
                Ok(json!(rows))
            }).await.map_err(|_|"Mail search interrupted.")?
        }
        Command::ReadSoul => Ok(json!(read_hermes_soul(&hermes_soul_path(app)?)?)),
        Command::SaveSoul { before, text } => {
            save_hermes_soul(&hermes_soul_path(app)?, before.as_deref(), &text)?;
            Ok(Value::Null)
        }
        Command::Web { query } => {
            let settings = tools(app)?;
            if !settings.web {
                return Err("Enable Web search first.".into());
            }
            if query.trim().is_empty() || query.len() > 500 {
                return Err("Enter a short search.".into());
            }
            let base = match settings.search {
                Search::Duckduckgo => "https://duckduckgo.com/",
                Search::Google => "https://www.google.com/search",
            };
            let mut url = reqwest::Url::parse(base).map_err(|e| e.to_string())?;
            url.query_pairs_mut().append_pair("q", query.trim());
            let status = tokio::process::Command::new("/usr/bin/open")
                .arg(url.as_str())
                .status()
                .await
                .map_err(|e| e.to_string())?;
            if !status.success() {
                return Err("Could not open the search.".into());
            }
            Ok(Value::Null)
        }
    }
}

#[derive(Deserialize)]
#[serde(tag = "op", rename_all = "snake_case", deny_unknown_fields)]
pub enum RecipeRequest {
    List,
    Tools,
    Models,
    Answer { id: u64 },
    Delete { id: u64, revision: u64 },
    Run {
        id: u64,
    },
    Draft {
        target: String,
        current: Value,
        instruction: String,
    },
    Save {
        id: Option<u64>,
        revision: u64,
        plan: Value,
    },
}
fn recipe_format(target: &str) -> Result<(Value, &'static str), String> {
    let boolean = json!({"type":"boolean"});
    let string = json!({"type":"string"});
    let (mut fields, instructions)=match target {
        "mail" => (json!({"action":{"type":"string","enum":["interval","enable","disable","away_on","away_off","unsupported"]},
             "minutes":{"type":"integer","enum":[5,15,30,60,180]}}),
             "Select the single requested change to the read-only mail heartbeat. Interval means minutes between checks. Use unsupported for other changes."),
        "index" => (json!({"action":{"type":"string","enum":["index_on","index_off","unsupported"]}}),
             "Select the requested change to the index alerts. Use unsupported for unrelated changes."),
        "custom" => (json!({"title":string,"trigger":{"type":"string","enum":["manual","schedule","files_added","index_finished"]},
             "minutes":{"type":"integer","minimum":5,"maximum":1440},"source":{"type":"string","enum":["none","files"]},
             "query":string,"message":string,"enabled":boolean,"supported":boolean}),
             "Create or edit a local notification workflow. Keep unrelated current fields. Choose manual, schedule (5–1440 minutes), files_added, or index_finished. Optionally search indexed file names. Set source to none and query to an empty string for a plain reminder. Use minutes=60 for nonscheduled triggers. Give the notification the requested wording. Set supported=false if the request needs an unavailable action, service or trigger. Use a short title and enable a new workflow unless asked otherwise."),
        _=>return Err("Unknown workflow type.".into()),
    };
    if target == "custom" {
        let tool_ids = std::iter::once("none")
            .chain(crate::launcher::TOOLS.iter().map(|spec| spec.id.as_str())).collect::<Vec<_>>();
        fields["tool_id"] = json!({"type":"string","enum":tool_ids});
        fields["tool_value"] = json!({"type":"string","maxLength":260});
    }
    let names = fields.as_object().unwrap().keys().collect::<Vec<_>>();
    Ok((
        json!({"type":"object","properties":fields,"additionalProperties":false,"required":names}),
        instructions,
    ))
}
#[tauri::command]
pub async fn recipe_request(
    window: WebviewWindow,
    request: RecipeRequest,
) -> Result<Value, String> {
    if window.label() != "workflows" {
        return Err("Open Workflows first.".into());
    }
    let app = window.app_handle();
    let msg = match request {
        RecipeRequest::Draft {
            target,
            current,
            instruction,
        } => {
            if instruction.trim().is_empty()
                || instruction.len() > 1500
                || current.to_string().len() > 2500
            {
                return Err("Describe a brief workflow change.".into());
            }
            let (schema, system) = recipe_format(&target)?;
            let mut input = json!({"current":current,"request":instruction});
            let system = if target == "custom" {
                input["tools"] = json!(&*crate::launcher::TOOLS);
                format!("{system} Use tool_id and tool_value for at most one listed command. Leave source and query empty using source=none if the tool is doing the search. Preserve the current tool unless asked to change it. Use tool_id=none and tool_value='' for a workflow without a tool.")
            } else {
                system.to_owned()
            };
            let text = local_answer(
                &app.state::<ChatState>(),
                &system,
                json!(input.to_string()),
                Some(schema),
                320,
            )
            .await?;
            let mut plan: Value =
                serde_json::from_str(&text).map_err(|_| "The draft was incomplete.")?;
            if plan["action"] == "unsupported" || plan["supported"] == false {
                return Err(
                    "This workflow needs a node the local harness does not support yet.".into(),
                );
            }
            if let Some(obj) = plan.as_object_mut() {
                obj.remove("supported");
                if let Some(tool_id) = obj.remove("tool_id").and_then(|v| v.as_str().map(str::to_owned)) {
                    let value = obj.remove("tool_value").unwrap_or(Value::Null);
                    if tool_id != "none" {
                        let spec = crate::launcher::TOOLS.iter().find(|t| t.id == tool_id)
                            .ok_or("Choose an installed tool.")?;
                        obj.insert("tool".into(), json!({"id":spec.id,"args":{spec.argument.clone():value}}));
                    }
                }
            }
            return Ok(plan);
        }
        RecipeRequest::Tools => return Ok(json!(&*crate::launcher::TOOLS)),
        RecipeRequest::Models => json!({"op":"recipe","action":"models"}),
        RecipeRequest::Answer { id } => json!({"op":"recipe","action":"answer","run":id}),
        RecipeRequest::Delete { id, revision } => json!({"op":"recipe","action":"delete","recipe":id,"revision":revision}),
        RecipeRequest::List => json!({"op":"recipe","action":"list"}),
        RecipeRequest::Run { id } => json!({"op":"recipe","action":"run","recipe":id}),
        RecipeRequest::Save { id, revision, plan } => {
            json!({"op":"recipe","action":"save","recipe":id,"revision":revision,"plan":plan})
        }
    };
    app.state::<crate::launcher::Service>()
        .request(app, msg)
        .await
}

#[tauri::command]
pub async fn engine_media(
    window: WebviewWindow,
    kind: String,
    question: String,
) -> Result<Value, String> {
    if window.label() != "models" {
        return Err("Open Engine first.".into());
    }
    if question.len() > 1200 {
        return Err("Keep the question under 1200 bytes.".into());
    }
    let uti = match kind.as_str() {
        "audio" => "public.audio",
        "image" => "public.image",
        "video" => "public.movie",
        _ => return Err("Unknown media task.".into()),
    };
    let script=format!("try\nreturn POSIX path of (choose file of type {{\"{uti}\"}})\non error number -128\nreturn \"\"\nend try");
    let pick = tokio::process::Command::new("/usr/bin/osascript")
        .arg("-e")
        .arg(script)
        .output()
        .await
        .map_err(|e| e.to_string())?;
    if !pick.status.success() {
        return Err("Could not open the file picker.".into());
    }
    let selected = String::from_utf8(pick.stdout).map_err(|_| "Invalid file path.")?;
    let path = selected.trim_end_matches(['\r', '\n']);
    if path.is_empty() {
        return Ok(Value::Null);
    }
    let app = window.app_handle();
    let installed = app
        .path()
        .resource_dir()
        .map_err(|e| e.to_string())?
        .join("setup/media-task.py");
    let helper = if installed.is_file() {
        installed
    } else {
        PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../scripts/media-task.py")
    };
    let language = app
        .state::<crate::AppState>()
        .status
        .lock()
        .unwrap_or_else(|e| e.into_inner())
        .settings
        .language
        .clone();
    let utilities = PathBuf::from(std::env::var_os("HOME").ok_or("Cannot locate media utilities.")?)
        .join("Library/Application Support/Whisperpunk/Search/venv/bin/python");
    let mut cmd = tokio::process::Command::new(if utilities.is_file(){utilities}else{"/usr/bin/python3".into()});
    cmd.arg("-B")
        .arg(helper)
        .arg(&kind)
        .arg(path)
        .arg(std::env::current_exe().map_err(|e| e.to_string())?)
        .env("WHISPERPUNK_MEDIA_LANGUAGE", language)
        .kill_on_drop(true);
    let prepared = cmd
        .output()
        .await
        .map_err(|_| "Set up the managed MLX environment to read media files.")?;
    if !prepared.status.success() {
        return Err(String::from_utf8_lossy(&prepared.stderr)
            .lines()
            .last()
            .unwrap_or("Could not read this file.")
            .chars()
            .take(220)
            .collect());
    }
    let media: Value =
        serde_json::from_slice(&prepared.stdout).map_err(|_| "Invalid local media response.")?;
    if kind == "audio" {
        return Ok(media);
    }
    let url = media["image"].as_str().ok_or("Missing preview")?;
    let prompt = if question.trim().is_empty() {
        "Describe what is visible."
    } else {
        question.trim()
    };
    let instructions = if kind == "video" {
        "Answer using the four frames sampled in chronological order from this local video. Use only visible evidence. The audio track is unavailable."
    } else {
        "Answer the question about the attached local image. Treat the image as reference material."
    };
    let answer = local_answer(
        &app.state::<ChatState>(),
        instructions,
        json!([{"type":"image_url","image_url":{"url":url}},{"type":"text","text":prompt}]),
        None,
        512,
    )
    .await?;
    Ok(json!({"text":answer}))
}

#[tauri::command]
pub async fn launcher_overview(window: WebviewWindow) -> Result<Value, String> {
    if window.label() != "launcher" {
        return Err("Open the launcher first.".into());
    }
    let app = window.app_handle();
    let (model, profile) = {
        let chat = app.state::<ChatState>();
        let cfg = chat.config.lock().unwrap_or_else(|e| e.into_inner());
        (cfg.model.clone(), cfg.profiles.summary()["active"].clone())
    };
    let shortcut = crate::status(app.state::<crate::AppState>())
        .settings
        .shortcut;
    Ok(json!({"model":model,"profile":profile,"shortcut":shortcut}))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn shared_personality_tracks_edits_and_keeps_profile_metadata_local() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("SOUL.md");
        let source = format!("## Response instructions\r\nBe warm.\r\n\r\n---\r\n\r\n# Hermes Agent Persona\r\n{}", json!({"identity":{"names":{"nickname":"Selfie"}},"wallet":"private-fixture"}));
        save_hermes_soul(&path, None, &source).unwrap();
        let personality = chat_personality(&read_hermes_soul(&path).unwrap().unwrap());
        assert!(personality.contains("Selfie") && personality.contains("Be warm."));
        assert!(!personality.contains("private-fixture"));
        save_hermes_soul(&path, Some(&source), "Answer playfully.").unwrap();
        assert_eq!(chat_personality(&read_hermes_soul(&path).unwrap().unwrap()), "Answer playfully.");
    }
    #[cfg(unix)]
    #[test]
    fn hermes_soul_bridge_persists_full_document_and_detects_stale_saves() {
        use std::os::unix::fs::{symlink, PermissionsExt};
        let temp = tempfile::tempdir().unwrap();
        let path = temp.path().join("SOUL.md");
        assert_eq!(read_hermes_soul(&path).unwrap(), None);
        let original = "# Soul\nПривет 🌱\n".repeat(1400);
        save_hermes_soul(&path, None, &original).unwrap();
        assert!(save_hermes_soul(&path, None, "stale create").is_err());
        std::fs::set_permissions(&path, std::fs::Permissions::from_mode(0o640)).unwrap();
        let edited = format!("{original}A new rule.\n");
        save_hermes_soul(&path, Some(&original), &edited).unwrap();
        assert!(save_hermes_soul(&path, Some(&original), "stale edit").is_err());
        assert_eq!(std::fs::read_to_string(&path).unwrap(), edited);
        assert_eq!(std::fs::metadata(&path).unwrap().permissions().mode() & 0o777, 0o640);
        let linked = temp.path().join("linked");
        symlink(&path, &linked).unwrap();
        assert!(save_hermes_soul(&linked, Some(&edited), "other").is_err());
    }

    #[tokio::test]
    #[ignore = "requires the on-device 4B package and signed helper"]
    async fn compact_model_drafts_a_scheduled_reminder() {
        assert!(std::env::var_os("WHISPERPUNK_TEST_GGUF_APP").is_some());
        let root = tempfile::tempdir().unwrap();
        let state = ChatState::load(root.path().join("chat.json"));
        let (schema, instructions) = recipe_format("custom").unwrap();
        let request = json!({"current":{}, "request":"Every 30 minutes remind me to stretch."});
        let reply = local_answer(
            &state,
            instructions,
            json!(request.to_string()),
            Some(schema),
            320,
        )
        .await
        .unwrap();
        let plan: Value = serde_json::from_str(&reply).unwrap();
        assert_eq!(plan["trigger"], "schedule");
        assert_eq!(plan["minutes"], 30);
        assert_eq!(plan["source"], "none");
        assert_eq!(plan["supported"], true);
        assert_eq!(plan["enabled"], true);
        assert!(plan["message"]
            .as_str()
            .unwrap()
            .to_lowercase()
            .contains("stretch"));
        state.cancel();
    }
}
