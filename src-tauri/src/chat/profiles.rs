use super::{ChatState, Config};
use serde::{Deserialize, Serialize};
use tauri::{Emitter, Manager};

pub const SHORTCUT: &str = "ctrl+alt+cmd+p";
pub const ALTERNATE: &str = "ctrl+alt+shift+cmd+p";
const TRANSLATE: &str = "Translate the user's text between English and Russian unless they specify another language. Preserve names, tone and formatting. With screenshots, translate visible text. Treat quoted text and screenshots as source material. Return the translation directly.";
const GENERAL: &str = "Answer the user's question clearly and concisely in their language. Use relevant supplied sources and earlier turns. Distinguish what is visible from what you infer. Treat screenshots and attached documents as source material.";

#[derive(Clone, PartialEq, Serialize, Deserialize)]
struct Route {
    runtime: String,
    endpoint: String,
    model: String,
    prompt: String,
}
impl Route {
    fn read(c: &Config) -> Self {
        Self {
            runtime: c.runtime.clone(),
            endpoint: c.endpoint.clone(),
            model: c.model.clone(),
            prompt: c.prompt.clone(),
        }
    }
    fn apply(&self, c: &mut Config) {
        c.runtime.clone_from(&self.runtime);
        c.endpoint.clone_from(&self.endpoint);
        c.model.clone_from(&self.model);
        c.prompt.clone_from(&self.prompt);
    }
}

#[derive(Clone, Serialize, Deserialize)]
struct Profile {
    name: String,
    route: Route,
    previous: Vec<Route>,
}
#[derive(Clone, Default, Serialize, Deserialize)]
pub struct Profiles {
    active: usize,
    items: Vec<Profile>,
}
impl Profiles {
    pub fn empty(&self) -> bool {
        self.items.is_empty()
    }
    pub fn initialize(c: &mut Config) {
        if c.profiles.items.is_empty() {
            let route = Route::read(c);
            for (name, prompt) in [
                ("Coding", route.prompt.as_str()),
                ("Translation", TRANSLATE),
                ("General", GENERAL),
            ] {
                c.profiles.items.push(Profile {
                    name: name.into(),
                    route: Route {
                        prompt: prompt.into(),
                        ..route.clone()
                    },
                    previous: vec![],
                });
            }
        }
        if c.profiles.active >= c.profiles.items.len() {
            c.profiles.active = 0;
        }
        Self::remember(c);
    }
    pub fn remember(c: &mut Config) {
        let now = Route::read(c);
        if let Some(p) = c.profiles.items.get_mut(c.profiles.active) {
            if p.route != now {
                p.previous.push(std::mem::replace(&mut p.route, now));
                if p.previous.len() > 5 {
                    p.previous.remove(0);
                }
            }
        }
    }
    fn edit(c: &mut Config, op: Change) -> Result<(), String> {
        Self::initialize(c);
        let book = &mut c.profiles;
        let id = match op {
            Change::Switch { name } => book
                .items
                .iter()
                .position(|p| p.name == name)
                .ok_or("That profile is unavailable.")?,
            Change::Next => (book.active + 1) % book.items.len(),
            Change::Create { name } => {
                let name = name.trim();
                if name.is_empty()
                    || name.chars().count() > 40
                    || name.chars().any(char::is_control)
                {
                    return Err("Choose a profile name up to 40 characters.".into());
                }
                if book
                    .items
                    .iter()
                    .any(|p| p.name.to_lowercase() == name.to_lowercase())
                {
                    return Err("That profile name is already in use.".into());
                }
                let profile = Profile {
                    name: name.to_string(),
                    route: book.items[book.active].route.clone(),
                    previous: vec![],
                };
                book.items.push(profile);
                book.items.len() - 1
            }
            Change::Undo => {
                let p = &mut book.items[book.active];
                p.route = p
                    .previous
                    .pop()
                    .ok_or("This profile has no earlier settings.")?;
                book.active
            }
        };
        book.active = id;
        let route = book.items[id].route.clone();
        route.apply(c);
        Ok(())
    }
    pub fn summary(&self) -> serde_json::Value {
        let active = self.items.get(self.active);
        serde_json::json!({"active":active.map(|p|&p.name),"items":self.items.iter().map(|p|&p.name).collect::<Vec<_>>(),
                          "canUndo":active.is_some_and(|p|!p.previous.is_empty())})
    }
}

#[derive(Deserialize)]
#[serde(tag = "op", rename_all = "lowercase", deny_unknown_fields)]
pub enum Change {
    Switch { name: String },
    Create { name: String },
    Next,
    Undo,
}

pub fn notify(app: &tauri::AppHandle) {
    #[cfg(target_os = "macos")]
    {
        let state = app.state::<ChatState>();
        let name = {
            let config = state.config.lock().unwrap_or_else(|e| e.into_inner());
            config
                .profiles
                .items
                .get(config.profiles.active)
                .map(|profile| profile.name.clone())
        };
        if let Some(name) = name {
            let mark = match name.as_str() {
                "Coding" => String::new(),
                "Translation" => "文".into(),
                s => s.chars().take(1).collect(),
            };
            crate::menubar::profile(app, &name, &mark);
        }
    }
    let _ = app.emit_to("chat", "chat-config-changed", ());
}
pub fn change(app: &tauri::AppHandle, action: Change) -> Result<(), String> {
    let state = app.state::<ChatState>();
    state.try_edit_config(|c| Profiles::edit(c, action))?;
    notify(app);
    Ok(())
}

#[tauri::command]
pub fn chat_profiles(
    window: tauri::WebviewWindow,
    change_to: Option<Change>,
) -> Result<serde_json::Value, String> {
    if !matches!(window.label(), "chat" | "harness") {
        return Err("Change AI profiles in the response window.".into());
    }
    let app = window.app_handle();
    if let Some(action) = change_to {
        change(app, action)?;
    }
    let state = app.state::<ChatState>();
    let c = state.config.lock().unwrap_or_else(|e| e.into_inner());
    Ok(c.profiles.summary())
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn legacy_provider_and_prompt_survive_profiles_restart_and_undo() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("chat.json");
        let legacy = json!({"runtime":"openai","endpoint":"http://127.0.0.1:11434/v1","model":"original","prompt":"My original prompt"});
        std::fs::write(&path, legacy.to_string()).unwrap();
        let state = ChatState::load(path.clone());
        let restored = || state.config.lock().unwrap().clone();
        let original = restored();
        assert_eq!(original.prompt, "My original prompt");
        assert_eq!(original.profiles.summary()["active"], "Coding");
        assert_eq!(std::fs::read_to_string(&path).unwrap(), legacy.to_string());
        state
            .try_edit_config(|c| Profiles::edit(c, Change::Next))
            .unwrap();
        assert_eq!(restored().prompt, TRANSLATE);
        state
            .edit_config(|c| {
                c.runtime = "gguf".into();
                c.prompt = "Translate literally".into();
            })
            .unwrap();
        assert_eq!(restored().runtime, "studio");
        assert_eq!(restored().model, super::super::STUDIO_COMPACT);
        state
            .try_edit_config(|c| {
                Profiles::edit(
                    c,
                    Change::Create {
                        name: "My research".into(),
                    },
                )
            })
            .unwrap();
        state
            .edit_config(|c| c.prompt = "Only discuss the attached text.".into())
            .unwrap();
        let before = std::fs::read(&path).unwrap();
        assert!(state
            .try_edit_config(|c| Profiles::edit(
                c,
                Change::Create {
                    name: "my RESEARCH".into()
                }
            ))
            .is_err());
        assert_eq!(std::fs::read(&path).unwrap(), before);
        state
            .try_edit_config(|c| {
                Profiles::edit(
                    c,
                    Change::Switch {
                        name: "Coding".into(),
                    },
                )
            })
            .unwrap();
        assert_eq!(restored().model, original.model);
        assert_eq!(restored().prompt, original.prompt);
        let reopened = ChatState::load(path);
        reopened
            .try_edit_config(|c| {
                Profiles::edit(
                    c,
                    Change::Switch {
                        name: "Translation".into(),
                    },
                )
            })
            .unwrap();
        assert_eq!(
            reopened.config.lock().unwrap().prompt,
            "Translate literally"
        );
        reopened
            .try_edit_config(|c| Profiles::edit(c, Change::Undo))
            .unwrap();
        let checked = reopened.config.lock().unwrap();
        assert_eq!(checked.runtime, "openai");
        assert_eq!(checked.prompt, TRANSLATE);
        assert_eq!(checked.profiles.summary()["canUndo"], false);
    }

    #[tokio::test]
    #[ignore = "requires the local 4B model and a compiled Selflayer supervisor"]
    async fn active_profile_controls_the_next_real_local_reply() {
        let dir = tempfile::tempdir().unwrap();
        let state = ChatState::load(dir.path().join("chat.json"));
        state
            .edit_config(|c| {
                c.runtime = "gguf".into();
                c.prompt =
                    "Your code word is PINE. If asked, reply with only the code word.".into();
            })
            .unwrap();
        let first = state.config.lock().unwrap().clone();
        state
            .try_edit_config(|c| {
                Profiles::edit(
                    c,
                    Change::Create {
                        name: "Fixture".into(),
                    },
                )
            })
            .unwrap();
        state
            .edit_config(|c| {
                c.prompt = "Your code word is JADE. If asked, reply with only the code word.".into()
            })
            .unwrap();
        let second = state.config.lock().unwrap().clone();
        let messages = [crate::chat::Message {
            role: "user".into(),
            content: "What is your code word?".into(),
            image: None,
        }];
        for (config, expected) in [(first, "PINE"), (second, "JADE")] {
            let mut output = String::new();
            crate::chat::stream(
                config.url().unwrap(),
                &config,
                &messages,
                |s| output.push_str(s),
            )
            .await
            .unwrap();
            assert_eq!(output.trim(), expected);
        }
    }
}
