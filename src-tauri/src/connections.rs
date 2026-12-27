// Settings can preflight access without running a tool or requesting consent.
use crate::{chat, engine, launcher, mac_actions, notifications};
use serde_json::{json, Value};
use std::{sync::atomic::AtomicU64, time::Duration};
use tauri::{Manager, WebviewWindow};
use tokio::{process::Command, time::timeout};

fn settings(window: &WebviewWindow) -> Result<(), String> {
    if window.label() != "settings" {
        return Err("Open Selflayer Settings.".into());
    }
    Ok(())
}

async fn native(request: Option<String>) -> Result<Value, String> {
    tokio::task::spawn_blocking(move || {
        let seconds = if request.is_some() { 125 } else { 8 };
        mac_actions::helper_request(
            json!({"kind": "access_status", "request": request}),
            0,
            &AtomicU64::new(0),
            Duration::from_secs(seconds),
        )
    })
    .await
    .map_err(|e| e.to_string())?
}

async fn local(script: &str, args: &[&str]) -> Result<Value, String> {
    let output = timeout(
        Duration::from_secs(15),
        Command::new("/usr/bin/python3")
            .arg("-B")
            .arg(engine::setup_script(script))
            .args(args)
            .kill_on_drop(true)
            .output(),
    )
    .await
    .map_err(|_| "Local check timed out")?
    .map_err(|_| "Cannot start local check")?;
    if !output.status.success() {
        return Err("Local check unavailable".into());
    }
    serde_json::from_slice(&output.stdout).map_err(|_| "Invalid local status".into())
}

async fn studio() -> &'static str {
    let Ok(key) = chat::studio_key() else {
        return "unconfigured";
    };
    let Ok(client) = reqwest::Client::builder()
        .no_proxy()
        .redirect(reqwest::redirect::Policy::none())
        .timeout(Duration::from_secs(3))
        .build()
    else {
        return "unknown";
    };
    let Ok(response) = client
        .get("http://127.0.0.1:8888/v1/models")
        .bearer_auth(key)
        .send()
        .await
    else {
        return "offline";
    };
    match response.status().as_u16() {
        401 | 403 => "denied",
        200 => match response.json::<Value>().await {
            Ok(v) if v["data"].is_array() => "ready",
            _ => "unknown",
        },
        _ => "unknown",
    }
}

#[tauri::command]
pub async fn connection_check(window: WebviewWindow, group: String) -> Result<Value, String> {
    settings(&window)?;
    match group.as_str() {
        "mac" => Ok(json!({
            "microphone": match crate::audio::microphone_permission() {
                "authorized" => "ready", "not_requested" => "ask", "unknown" => "unknown", _ => "denied"
            },
            "accessibility": if crate::accessible() { "ready" } else { "denied" }
        })),
        "native" => native(None).await,
        "notifications" => Ok(json!({"notifications": notifications::access_status().await?})),
        "studio" => Ok(json!({"studio":studio().await})),
        "gmail_test" => local("connections.py", &["gmail"]).await,
        "services" => local("connections.py", &[]).await,
        "tools" => {
            let tools = chat::workbench::tools(window.app_handle())?;
            let enabled = |on| if on { "enabled" } else { "off" };
            let key = |present| {
                if present {
                    "configured"
                } else {
                    "unconfigured"
                }
            };
            Ok(
                json!({"web":enabled(tools.web), "cli":enabled(tools.cli), "mail":enabled(tools.gmail),
                "gemini":key(chat::gemini_key().is_ok()),"openrouter":key(chat::openrouter_key().is_ok())}),
            )
        }
        // Importing the Hermes tool registry is heavier, so only do it on demand.
        "catalog" => {
            let rows = local("hermes_catalog.py", &["tools"]).await?;
            Ok(Value::Array(
                rows.as_array()
                    .ok_or("No tool registry")?
                    .iter()
                    .filter_map(|row| {
                        Some(
                            json!({"name":row["name"].as_str()?, "label":row["label"].as_str(),
                    "platform":row["platform_label"].as_str(), "enabled":row["enabled"].as_bool()?, "tools":row["tools"].as_array()?.iter()
                        .filter_map(Value::as_str).take(200).collect::<Vec<_>>() }),
                        )
                    })
                    .collect(),
            ))
        }
        _ => Err("Unknown check".into()),
    }
}

fn automation(id: &str) -> bool {
    matches!(
        id,
        "com.apple.Notes"
            | "com.google.Chrome"
            | "com.apple.Safari"
            | "org.chromium.Chromium"
            | "com.brave.Browser"
            | "com.microsoft.edgemac"
            | "com.vivaldi.Vivaldi"
    )
}
fn pane(id: &str) -> Option<String> {
    let name = match id {
        "microphone" => "Microphone",
        "accessibility" => "Accessibility",
        "calendar" => "Calendars",
        "location" => "LocationServices",
        "contacts" => "Contacts",
        "reminders" => "Reminders",
        "screen" => "ScreenCapture",
        "files" => "FilesAndFolders",
        "notifications" => {
            return Some(
                "x-apple.systempreferences:com.apple.Notifications-Settings.extension".into(),
            )
        }
        _ if automation(id) => "Automation",
        _ => return None,
    };
    Some(format!(
        "x-apple.systempreferences:com.apple.preference.security?Privacy_{name}"
    ))
}

#[tauri::command]
pub async fn connection_action(
    window: WebviewWindow,
    id: String,
    action: String,
) -> Result<(), String> {
    if !matches!(window.label(),"widgets"|"companion") || action != "settings" || id != "location" {
        settings(&window)?;
    }
    let mut open = Command::new("/usr/bin/open");
    match (action.as_str(), id.as_str()) {
        ("settings", _) => {
            open.arg(pane(&id).ok_or("Unknown permission")?);
        }
        ("launch", _) if automation(&id) => {
            open.args(["-b", &id]);
        }
        ("grant", "microphone") => {
            Command::new(engine::helper())
                .arg("--microphone")
                .status()
                .await
                .map_err(|e| e.to_string())?;
            return Ok(());
        }
        ("grant", "accessibility") => {
            return crate::request_accessibility(window.app_handle()).await
        }
        ("grant", "notifications") => return notifications::authorize().await.map(|_| ()),
        ("grant", _)
            if automation(&id)
                || matches!(
                    id.as_str(),
                    "screen" | "calendar" | "reminders" | "contacts"
                ) =>
        {
            return native(Some(id)).await.map(|_| ())
        }
        ("grant", "agenda") | ("revoke", "agenda") => {
            let verb = if action == "grant" {
                "calendar-on"
            } else {
                "calendar-off"
            };
            return local("hermes_memory.py", &[verb])
                .await
                .map(|_| ())
                .map_err(|_| "Connect Telegram memory in Harness first.".into());
        }
        ("manage", "clipboard") => {
            launcher::open_query(window.app_handle(), "clipboard:".into());
            return Ok(());
        }
        ("test", "files") => {
            return local("connections.py", &["folders"]).await.and_then(|v| {
                if v["files"] == "ready" {
                    Ok(())
                } else {
                    Err("Some folders are unavailable. Review Files and Folders.".into())
                }
            })
        }
        _ => return Err("Unsupported access action".into()),
    }
    if open.status().await.is_ok_and(|s| s.success()) {
        Ok(())
    } else {
        Err("Could not open this destination.".into())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn privacy_destinations_are_fixed() {
        assert!(pane("com.google.Chrome")
            .unwrap()
            .ends_with("Privacy_Automation"));
        for bad in ["com.apple.Terminal", "file:///", "-a", "../calendar"] {
            assert!(!automation(bad));
            assert!(pane(bad).is_none());
        }
    }
}
