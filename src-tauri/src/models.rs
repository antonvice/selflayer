//! On-disk model inventory and on-demand public Hub discovery.
use crate::chat::{self, ChatState};
use reqwest::{Client, Url};
use serde_json::{json, Value};
use std::{
    collections::BTreeSet,
    path::{Path, PathBuf},
    time::Duration,
};
use tauri::{AppHandle, Emitter, Manager, WebviewUrl, WebviewWindow, WebviewWindowBuilder};

pub fn show(app: &AppHandle) -> Result<(), String> {
    let window = match app.get_webview_window("models") {
        Some(w) => w,
        None => WebviewWindowBuilder::new(app, "models", WebviewUrl::App("models.html".into()))
            .title("Selflayer Engine")
            .inner_size(980., 720.)
            .min_inner_size(360., 310.)
            .prevent_overflow_with_margin(tauri::LogicalSize::new(24., 52.))
            .center()
            .build()
            .map_err(|e| e.to_string())?,
    };
    window.show().map_err(|e| e.to_string())?;
    window.set_focus().map_err(|e| e.to_string())
}

fn check(w: &WebviewWindow) -> Result<(), String> {
    if w.label() == "models" {
        Ok(())
    } else {
        Err("Open Models from the Selflayer menu.".into())
    }
}

#[tauri::command]
pub async fn models_open(window: WebviewWindow) -> Result<(), String> {
    if !matches!(window.label(), "chat" | "settings") {
        return Err("Open Models from Selflayer.".into());
    }
    show(window.app_handle())
}

fn client() -> Result<Client, String> {
    Client::builder()
        .redirect(reqwest::redirect::Policy::none())
        .timeout(Duration::from_secs(12))
        .build()
        .map_err(|_| "Could not open the model catalog connection.".into())
}

fn local_models(cache: &Path) -> Vec<Value> {
    let mut rows = Vec::new();
    if let Some(portable) = crate::gguf::catalog_in(cache) {
        rows.push(portable);
    }
    let mlx = managed_vision(cache);
    let skip_mlx = mlx.is_some();
    if let Some(row) = mlx {
        rows.push(row);
    }
    let Ok(repos) = std::fs::read_dir(cache) else {
        return rows;
    };
    let mut others = Vec::new();
    for entry in repos.flatten() {
        let name = entry.file_name();
        let Some(id) = name
            .to_str()
            .and_then(|n| n.strip_prefix("models--"))
            .map(|s| s.replace("--", "/"))
        else {
            continue;
        };
        if (id == chat::STUDIO_VISION && skip_mlx)
            || (id == "unsloth/Qwen3.5-4B-GGUF" && rows.iter().any(|r| r["runtime"] == "gguf"))
        {
            continue;
        }
        let repo = entry.path();
        let refs = repo.join("snapshots");
        if !std::fs::read_dir(&refs)
            .is_ok_and(|mut it| it.any(|f| f.is_ok_and(|p| p.path().is_dir())))
        {
            continue;
        }
        // Hugging Face stores each asset once in blobs even when multiple revisions reference it.
        let bytes = std::fs::read_dir(repo.join("blobs"))
            .ok()
            .into_iter()
            .flatten()
            .flatten()
            .filter(|f| !f.file_name().to_string_lossy().ends_with(".incomplete"))
            .filter_map(|f| f.metadata().ok())
            .filter(|m| m.is_file())
            .map(|m| m.len())
            .sum::<u64>();
        others.push(
            json!({"id":id,"source":"Shared Hugging Face cache","runtime":"cache",
            "bytes":bytes,"availability":"Cached files","canSelect":false}),
        );
    }
    others.sort_by(|a, b| a["id"].as_str().cmp(&b["id"].as_str()));
    rows.extend(others);
    rows
}

async fn inventory() -> Result<Vec<Value>, String> {
    let cache = cache_dir().ok_or("Could not locate the shared model cache.")?;
    tauri::async_runtime::spawn_blocking(move || local_models(&cache))
        .await
        .map_err(|_| "Model inventory was interrupted.".into())
}

pub(crate) fn cache_dir() -> Option<PathBuf> {
    std::env::var_os("HF_HUB_CACHE")
        .map(PathBuf::from)
        .or_else(|| std::env::var_os("HF_HOME").map(|p| PathBuf::from(p).join("hub")))
        .or_else(|| {
            std::env::var_os("HOME").map(|p| PathBuf::from(p).join(".cache/huggingface/hub"))
        })
}

fn managed_vision(cache: &Path) -> Option<Value> {
    let model: Value =
        serde_json::from_str(include_str!("../../scripts/recipes/local-vision.json")).ok()?;
    let id = model["model"].as_str()?;
    let dir = cache
        .join(format!("models--{}", id.replace('/', "--")))
        .join("snapshots")
        .join(model["revision"].as_str()?);
    if !dir.is_dir() {
        return None;
    }
    let size = weight_bytes(&dir);
    let runtime = size.is_some();
    Some(
        json!({"id":id, "source":"Selflayer MLX", "runtime":"unsloth", "bytes":size,
        "quant":"4-bit", "canSelect":size.is_some() && runtime,
        "availability":if size.is_none() { "Incomplete snapshot" } else if !runtime { "Runtime missing" } else { "Installed" }}),
    )
}

fn weight_bytes(dir: &Path) -> Option<u64> {
    for name in [
        "config.json",
        "tokenizer.json",
        "preprocessor_config.json",
        "chat_template.jinja",
    ] {
        if dir.join(name).metadata().ok()?.len() == 0 {
            return None;
        }
    }
    let index: Value =
        serde_json::from_slice(&std::fs::read(dir.join("model.safetensors.index.json")).ok()?)
            .ok()?;
    let mut shards = BTreeSet::new();
    for value in index.get("weight_map")?.as_object()?.values() {
        let name = value.as_str()?;
        if Path::new(name).file_name()?.to_str()? != name || !name.ends_with(".safetensors") {
            return None;
        }
        shards.insert(name);
    }
    if shards.is_empty() {
        return None;
    }
    let mut total = 0u64;
    for name in shards {
        let shard = dir.join(name).metadata().ok()?;
        if !shard.is_file() || shard.len() == 0 {
            return None;
        }
        total = total.checked_add(shard.len())?;
    }
    Some(total)
}

pub fn valid_repo(id: &str) -> bool {
    let parts: Vec<_> = id.split('/').collect();
    (1..=2).contains(&parts.len()) && parts.iter().all(|p| valid_component(p))
}
fn valid_component(s: &str) -> bool {
    !s.is_empty()
        && s.len() <= 128
        && !s.starts_with('.')
        && !s.contains("..")
        && s.bytes()
            .all(|c| c.is_ascii_alphanumeric() || matches!(c, b'_' | b'.' | b'-'))
}

fn free_disk(path: &Path) -> Option<u64> {
    let out = std::process::Command::new("/bin/df")
        .arg("-Pk")
        .arg(path)
        .output()
        .ok()?;
    if !out.status.success() {
        return None;
    }
    std::str::from_utf8(&out.stdout)
        .ok()?
        .lines()
        .nth(1)?
        .split_whitespace()
        .nth(3)?
        .parse::<u64>()
        .ok()?
        .checked_mul(1024)
}

#[tauri::command]
pub async fn models_catalog(window: WebviewWindow) -> Result<Value, String> {
    check(&window)?;
    let directory = window
        .app_handle()
        .path()
        .app_data_dir()
        .map_err(|e| e.to_string())?;
    let hardware = if let Ok(resources) = window.app_handle().path().resource_dir() {
        tokio::process::Command::new("/usr/bin/python3")
                .arg("-B")
                .arg(resources.join("setup/model-hardware.py"))
                .env("WHISPERPUNK_DATA_DIR", &directory)
                .output()
                .await.ok()
                .filter(|out| out.status.success())
                .and_then(|out| serde_json::from_slice::<Value>(&out.stdout).ok())
    } else { None };
    let cache = cache_dir();
    let disk = cache
        .as_deref()
        .and_then(|p| p.ancestors().find(|a| a.is_dir()))
        .and_then(free_disk);
    let mut rows = inventory().await?;
    for row in &mut rows {
        if let Some(runtime @ ("gguf" | "unsloth")) = row["runtime"].as_str() {
            let prior = hardware
                .as_ref()
                .and_then(|h| chat::benchmark::previous(&directory, runtime, h));
            if let Some(value) = prior {
                row["check"] = value;
            }
        }
    }
    #[cfg(unix)]
    let compact = Some(chat::compact::enabled(&directory));
    #[cfg(not(unix))]
    let compact: Option<bool> = None;
    let selected = chat::chat_config(window.state::<ChatState>());
    #[cfg(target_os = "macos")]
    let pressure = crate::memory_pressure::background_limit(window.app_handle());
    #[cfg(not(target_os = "macos"))]
    let pressure: Option<&str> = None;
    let standalone = std::env::var_os("HOME")
        .map(PathBuf::from)
        .is_some_and(|home| {
            home.join("Library/Application Support/Whisperpunk/Engine/venv/bin/python")
                .is_file()
        });
    Ok(
        json!({"hardware":hardware,"freeDisk":disk,"rows":rows,"offline":[],
        "telegramCompact":compact,"pressure":pressure, "mlxSetup":cfg!(all(target_os="macos",target_arch="aarch64")) && !standalone,
        "selected":{"runtime":selected.runtime,"model":selected.model,"endpoint":selected.endpoint}}),
    )
}

#[tauri::command]
pub fn models_unload(window: WebviewWindow, runtime: String) -> Result<(), String> {
    check(&window)?;
    let _ = runtime;
    Err("Manage model residency in Unsloth Studio.".into())
}

#[tauri::command]
pub fn models_telegram_compact(window: WebviewWindow, enabled: bool) -> Result<(), String> {
    check(&window)?;
    #[cfg(unix)]
    {
        let root = window.state::<crate::RuntimeDirectory>();
        chat::compact::set_enabled(&root.0, enabled).map_err(|e| e.to_string())
    }
    #[cfg(not(unix))]
    {
        let _ = enabled;
        Err("A Unix engine bridge is required.".into())
    }
}

#[tauri::command]
pub async fn models_benchmark(window: WebviewWindow, runtime: String) -> Result<Value, String> {
    check(&window)?;
    let directory = window
        .app_handle()
        .path()
        .app_data_dir()
        .map_err(|e| e.to_string())?;
    let result = chat::benchmark::measure(&window.state::<ChatState>(), &runtime).await?;
    chat::benchmark::save(&directory, &result)?;
    Ok(result)
}

#[tauri::command]
pub async fn models_install_engine(window: WebviewWindow, runtime: String) -> Result<(), String> {
    check(&window)?;
    let _ = runtime; // Backward-compatible IPC from an older open widget.
    crate::training::studio_open(window).await
}

#[tauri::command]
pub async fn models_select(
    window: WebviewWindow,
    runtime: String,
    model: String,
) -> Result<(), String> {
    check(&window)?;
    let preset = match (runtime.as_str(), model.as_str()) {
        ("blazer", "qwen3.5-4b") => Some("http://127.0.0.1:8080/v1"),
        ("ollama", "qwen3.5:4b") => Some("http://127.0.0.1:11434/v1"),
        _ => None,
    };
    if runtime == "gemini" {
        if !matches!(model.as_str(), "gemini-3.8-flash" | "gemini-3.6-flash" | "gemini-3.1-pro-preview" | "gemini-4-argon") {
            return Err("Choose a Gemini model from the Models menu.".into());
        }
    } else if preset.is_none() {
        let rows = inventory().await?;
        if !rows
            .iter()
            .any(|r| r["id"] == model && r["runtime"] == runtime && r["canSelect"] == true)
        {
            return Err("Choose an installed chat model from an available engine.".into());
        }
    }
    let state = window.state::<ChatState>();
    state.edit_config(|config| {
        config.model = model;
        if let Some(endpoint) = preset {
            config.endpoint = endpoint.into();
        } else if runtime == "gemini" {
            config.endpoint.clear();
        }
        config.runtime = runtime;
    })?;
    let _ = window
        .app_handle()
        .emit_to("chat", "chat-config-changed", ());
    Ok(())
}

async fn public_response(url: Url) -> Result<reqwest::Response, String> {
    client()?
        .get(url)
        .send()
        .await
        .map_err(|_| "Could not reach Hugging Face")?
        .error_for_status()
        .map_err(|e| {
            format!(
                "Hugging Face returned {}",
                e.status().map_or(0, |s| s.as_u16())
            )
        })
}
fn next_cursor(link: &str, requested: &Url) -> Option<String> {
    link.split(',')
        .find(|entry| entry.contains("rel=\"next\""))
        .and_then(|entry| entry.split_once('<')?.1.split_once('>'))
        .and_then(|(url, _)| Url::parse(url).ok())
        .filter(|url| url.origin() == requested.origin() && url.path() == requested.path())
        .and_then(|url| {
            url.query_pairs()
                .find(|(k, _)| k == "cursor")
                .map(|(_, v)| v.into_owned())
        })
}
async fn read_json(response: reqwest::Response) -> Result<Value, String> {
    response
        .json()
        .await
        .map_err(|_| "Hugging Face returned unreadable results.".into())
}

#[tauri::command]
pub async fn models_hub(window: WebviewWindow, query: String, format: Option<String>, sort: Option<String>) -> Result<Vec<Value>, String> {
    check(&window)?;
    let format = format.as_deref().unwrap_or("gguf");
    let sort = sort.as_deref().unwrap_or("downloads");
    if query.len() > 300 || !matches!(format, "all" | "gguf" | "mlx") || !matches!(sort, "downloads" | "lastModified") {
        return Err("Choose a model format and enter a shorter search.".into());
    }
    let mut url = Url::parse("https://huggingface.co/api/models").unwrap();
    {
        let mut p = url.query_pairs_mut();
        if query.trim().is_empty() {
            p.append_pair("author", if format == "mlx" { "mlx-community" } else { "unsloth" });
        } else { p.append_pair("search", query.trim()); }
        if format != "all" { p.append_pair("filter", format); }
        p.append_pair("limit", "30")
            .append_pair("sort", sort).append_pair("direction", "-1");
        for field in ["downloads", "pipeline_tag", "tags", "library_name", "gguf", "safetensors"] {
            p.append_pair("expand", field);
        }
    }
    let value = read_json(public_response(url).await?).await?;
    Ok(value.as_array().ok_or("Unexpected model list")?.iter().filter(|m|m["id"].as_str().is_some_and(valid_repo))
       .map(|m|json!({"id":m["id"],"task":m["pipeline_tag"],"format":hub_format(m, format),
           "downloads":m["downloads"], "parameters":m["gguf"]["total"].as_u64().or(m["safetensors"]["total"].as_u64()),
           "license":m["tags"].as_array().and_then(|tags|tags.iter().filter_map(Value::as_str).find_map(|tag|tag.strip_prefix("license:")))
       })).collect())
}

fn hub_format(m: &Value, filter: &str) -> &'static str {
    let tagged = |tag: &str| m["library_name"] == tag ||
        m["tags"].as_array().is_some_and(|tags| tags.iter().any(|v| v == tag));
    if filter == "gguf" || tagged("gguf") { "gguf" }
    else if filter == "mlx" || tagged("mlx") { "mlx" }
    else if m["safetensors"].is_object() || tagged("safetensors") { "safetensors" }
    else { "other" }
}

#[tauri::command]
pub async fn models_files(
    window: WebviewWindow,
    repo: String,
    revision: String,
    folder: String,
    cursor: Option<String>,
) -> Result<Value, String> {
    check(&window)?;
    if !valid_repo(&repo)
        || !valid_component(&revision)
        || folder.len() > 500
        || (!folder.is_empty() && !folder.split('/').all(valid_component))
    {
        return Err("Invalid model or folder.".into());
    }
    let mut url = Url::parse("https://huggingface.co/api/models/").unwrap();
    {
        let mut path = url.path_segments_mut().unwrap();
        path.pop_if_empty();
        for p in repo.split('/') {
            path.push(p);
        }
        path.push("tree").push(&revision);
        if !folder.is_empty() {
            for p in folder.split('/') {
                path.push(p);
            }
        }
    }
    url.query_pairs_mut().append_pair("limit", "100");
    if let Some(value) = cursor {
        if value.len() > 4096 {
            return Err("Invalid page cursor.".into());
        }
        url.query_pairs_mut().append_pair("cursor", &value);
    }
    let response = public_response(url.clone()).await?;
    let next = response
        .headers()
        .get("Link")
        .and_then(|v| v.to_str().ok())
        .and_then(|link| next_cursor(link, &url));
    let value = read_json(response).await?;
    let items: Vec<_> = value
        .as_array()
        .ok_or("Unexpected model file list")?
        .iter()
        .filter_map(|r| {
            let path = r["path"].as_str()?;
            let dir = r["type"] == "directory";
            (dir || path.ends_with(".gguf") || path.ends_with(".safetensors"))
                .then(|| json!({"path":path,"directory":dir,"bytes":r["size"]}))
        })
        .collect();
    Ok(json!({"items":items,"next":next}))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn managed_mlx_counts_all_unique_shards_and_requires_every_companion() {
        let recipe: Value =
            serde_json::from_str(include_str!("../../scripts/recipes/local-vision.json")).unwrap();
        assert_eq!(recipe["model"], chat::STUDIO_VISION);
        let temp = tempfile::tempdir().unwrap();
        let dir = temp.path();
        for file in [
            "config.json",
            "tokenizer.json",
            "preprocessor_config.json",
            "chat_template.jinja",
            "a.safetensors",
        ] {
            std::fs::write(dir.join(file), b"x").unwrap();
        }
        let index = dir.join("model.safetensors.index.json");
        std::fs::write(
            &index,
            br#"{"weight_map":{"q":"a.safetensors","k":"a.safetensors","v":"b.safetensors"}}"#,
        )
        .unwrap();
        assert_eq!(weight_bytes(dir), None);
        std::fs::write(dir.join("b.safetensors"), b"xx").unwrap();
        assert_eq!(weight_bytes(dir), Some(3));
        std::fs::write(index, br#"{"weight_map":{"q":"../a.safetensors"}}"#).unwrap();
        assert_eq!(weight_bytes(dir), None);
    }
    #[test]
    fn model_ids_and_pagination_stay_on_the_requested_catalog_path() {
        assert!(valid_repo("mlx-community/Qwen3.5-9B-4bit"));
        for id in [
            "../../someone",
            "a/b/c",
            "https://example.net/model",
            "a?cursor=b",
        ] {
            assert!(!valid_repo(id));
        }
        let base = Url::parse("https://huggingface.co/api/models/X/Y/tree/main").unwrap();
        let link =
            r#"<https://huggingface.co/api/models/X/Y/tree/main?cursor=QWJj%3D>; rel="next""#;
        assert_eq!(next_cursor(link, &base).as_deref(), Some("QWJj="));
        assert!(next_cursor(&link.replace("huggingface.co", "example.net"), &base).is_none());
        assert!(next_cursor(&link.replace("tree/main", "tree/other"), &base).is_none());
    }
}
