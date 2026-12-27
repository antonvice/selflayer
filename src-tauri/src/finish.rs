//! Fixed post-ASR pipeline. Model workers return results for controller-approved delivery.
use crate::engine::Process;
#[cfg(target_os = "macos")]
use tauri::Manager;
use std::{
    path::PathBuf,
    sync::{
        atomic::{AtomicU64, Ordering},
        mpsc, Arc,
    },
    time::Duration,
};

#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Mode {
    Dictation,
    Cleanup,
    Command,
    Question,
}
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum HelpPage {
    Guide,
    Commands,
    Shortcuts,
}
impl HelpPage {
    pub(super) fn spoken(text: &str) -> Option<Self> {
        let phrase = text.trim().trim_end_matches(['.', '?', '!']).to_lowercase();
        match phrase.as_str() {
            "show guide" | "покажи руководство" => Some(Self::Guide),
            "what can i say" | "show commands" | "покажи команды" => {
                Some(Self::Commands)
            }
            "show shortcuts" | "покажи сочетания клавиш" => {
                Some(Self::Shortcuts)
            }
            _ => None,
        }
    }
    pub fn panel(self) -> &'static str {
        match self {
            Self::Guide => "guide",
            Self::Commands => "actions",
            Self::Shortcuts => "shortcuts",
        }
    }
    pub fn title(self) -> &'static str {
        match self {
            Self::Guide => "Selflayer guide",
            Self::Commands => "Voice commands",
            Self::Shortcuts => "Keyboard shortcuts",
        }
    }
}
pub(crate) fn memory_text(text: &str) -> Option<&str> {
    let text = text.trim();
    let delimiter = |c: char| c.is_whitespace() || matches!(c, ':' | ',' | '.' | '!' | '—');
    let end = text.find(delimiter).unwrap_or(text.len());
    matches!(text[..end].to_lowercase().as_str(), "remember" | "запомни")
        .then(|| text[end..].trim_start_matches(delimiter))
}

pub enum Output {
    Text(String),
    Spoken(String),
    ShowHelp(HelpPage),
    PreviewTabs(String),
    Delivered {
        text: String,
        message: String,
    },
    #[cfg(target_os = "macos")]
    Action(crate::mac_actions::Candidate),
}
pub struct Job {
    pub generation: u64,
    pub mode: Mode,
    pub text: String,
    pub targets: Option<serde_json::Value>,
}
pub struct Reply {
    pub generation: u64,
    pub result: Result<Output, String>,
}

pub fn start(
    root: PathBuf,
    active: Arc<AtomicU64>,
) -> (mpsc::Sender<Job>, mpsc::Receiver<Reply>) {
    start_with_launcher(root, active, None)
}

pub fn start_with_launcher(
    _root: PathBuf,
    active: Arc<AtomicU64>,
    _app: Option<tauri::AppHandle>,
) -> (mpsc::Sender<Job>, mpsc::Receiver<Reply>) {
    let (tx, rx) = mpsc::channel::<Job>();
    let (out, results) = mpsc::channel();
    std::thread::spawn(move || {
        #[cfg(target_os = "macos")]
        let session = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH)
            .unwrap_or_default().as_nanos();
        #[cfg(target_os = "macos")]
        let mut note_number = 0u64;
        let mut s1: Option<Process> = None;
        loop {
            let Some(job) =
                crate::engine::receive_job(&rx, &mut [&mut s1], Duration::from_secs(600), None)
            else {
                break;
            };
            if active.load(Ordering::SeqCst) != job.generation {
                continue;
            }
            let result = (|| match job.mode {
                Mode::Dictation | Mode::Question => Ok(Output::Text(job.text)),
                Mode::Cleanup => {
                    if job.text.trim().is_empty() {
                        return Ok(Output::Text(String::new()));
                    }
                    if s1.is_none() {
                        s1 = Some(crate::engine::studio_process("cleanup")?);
                    }
                    let value = s1.as_mut().ok_or("S1 unavailable")?.request(
                        serde_json::json!({"text":job.text,"style":_app.as_ref().and_then(crate::companion::dictation_style)}),
                        job.generation,
                        &active,
                        Duration::from_secs(45),
                    )?;
                    let text = value["text"]
                        .as_str()
                        .ok_or("Invalid S1 response")?
                        .trim()
                        .to_string();
                    if text.is_empty() {
                        return Err("S1 returned empty text; dictation was not pasted".into());
                    }
                    Ok(Output::Text(text))
                }
                Mode::Command => {
                    let text = crate::ambient::request(&job.text).unwrap_or(&job.text);
                    #[cfg(target_os = "macos")]
                    if let Some(note) = memory_text(text) {
                        if note.is_empty() {
                            return Ok(Output::Spoken("Say remember, followed by the note".into()));
                        }
                        let app = _app.as_ref().ok_or("Memory service unavailable")?;
                        // Multiple notes in one Live session share the cancellation generation.
                        crate::companion::permit(app,job.generation,"write","Remember a new note")?;
                        note_number += 1;
                        tauri::async_runtime::block_on(app.state::<crate::launcher::Service>().request(
                            app, serde_json::json!({"op":"bar","action":"brain_remember","value":note,"surface":"voice",
                                "key":format!("voice-{session}-{note_number}")}),
                        ))?;
                        return Ok(Output::Spoken("Remembered".into()));
                    }
                    if let Some(query) = crate::ambient::tab_preview(text) {
                        return Ok(Output::PreviewTabs(query));
                    }
                    if let Some(page) = HelpPage::spoken(text) {
                        return Ok(Output::ShowHelp(page));
                    }
                    #[cfg(target_os = "macos")]
                    {
                        if let (Some(app), Some(tool)) = (&_app, crate::launcher::voice_tool(text)) {
                            if !matches!(tool["id"].as_str(), Some("find_files"|"convert"|"snippet")) {
                                crate::companion::permit(app,job.generation,"write","Create a notification")?;
                            }
                            let value = tauri::async_runtime::block_on(app.state::<crate::launcher::Service>()
                                .request(app, serde_json::json!({"op":"bar","action":"tool","tool":tool})))?;
                            return value["text"].as_str().map(|answer| Output::Spoken(answer.to_owned()))
                                .ok_or_else(|| "Invalid registered command result".into());
                        }
                        if !crate::mac_actions::looks_like_command(text) {
                            let value = crate::engine::studio_process("voice_answer")?.request(
                                serde_json::json!({"text": text, "personality": _app.as_ref().map(crate::chat::workbench::soul).transpose()?.unwrap_or_default()}),
                                job.generation,
                                &active,
                                // The first question can arrive while Studio is still loading Qwen.
                                Duration::from_secs(110),
                            )?;
                            return value["text"].as_str().map(|answer| Output::Spoken(answer.to_owned()))
                                .ok_or_else(|| "Invalid voice answer from Studio".into());
                        }
                        crate::mac_actions::validate_command(text)?;
                        // Reuse the same GLiDE weights for classification and target selection only.
                        let candidate = crate::mac_actions::decide(
                            text,
                            &mut crate::engine::mlx_process("glide_mlx.py", "--choices")?,
                            "studio",
                            job.generation,
                            &active,
                            job.targets.as_ref(),
                        );
                        candidate.and_then(|candidate| {
                            if let Some(app) = &_app {
                                let effect = match candidate.kind.as_str() {
                                    "close_app" | "close_tab" => "delete",
                                    "switch_tab" | "switch_window" | "previous_window" | "finder_search" | "open_app" => "read",
                                    _ => "write",
                                };
                                crate::companion::permit(app,job.generation,effect,&candidate.description)?;
                            }
                            Ok(Output::Action(candidate))
                        })
                    }
                    #[cfg(not(target_os = "macos"))]
                    {
                        Err("Voice actions are currently available on Mac".into())
                    }
                }
            })();
            if result.is_err() && job.mode == Mode::Cleanup {
                s1 = None;
            }
            if out
                .send(Reply {
                    generation: job.generation,
                    result,
                })
                .is_err()
            {
                break;
            }
        }
    });
    (tx, results)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn only_a_leading_remember_matches_the_memory_command() {
        assert_eq!(memory_text("Remember: Maya owns a Rose 29."), Some("Maya owns a Rose 29."));
        assert_eq!(memory_text("Запомни, купить чай."), Some("купить чай."));
        assert_eq!(memory_text("Remember."), Some(""));
        assert_eq!(memory_text("I remember December."), None);
        assert_eq!(memory_text("Remembering Maya"), None);
    }

    #[test]
    fn remember_is_literal_in_dictation_and_questions() {
        let root = tempfile::tempdir().unwrap();
        let (jobs, replies) = start(root.path().into(), Arc::new(AtomicU64::new(1)));
        for phrase in ["Remember to buy tea.", "Запомни, купить чай.", "Remember."] {
            for mode in [Mode::Dictation, Mode::Question] {
                jobs.send(Job { generation: 1, mode, text: phrase.into(), targets: None }).unwrap();
                let reply = replies.recv_timeout(Duration::from_secs(1)).unwrap().result.unwrap();
                assert!(matches!(reply, Output::Text(text) if text == phrase));
            }
        }
        #[cfg(target_os = "macos")]
        {
            jobs.send(Job { generation: 1, mode: Mode::Command, text: "Remember.".into(), targets: None }).unwrap();
            let reply = replies.recv_timeout(Duration::from_secs(1)).unwrap().result.unwrap();
            assert!(matches!(reply, Output::Spoken(text) if text.contains("followed by the note")));
        }
    }

    #[test]
    fn spoken_help_is_exact_and_only_routes_in_action_mode_without_a_model() {
        let root = tempfile::tempdir().unwrap();
        let (jobs, replies) = start(
            root.path().into(),
            Arc::new(AtomicU64::new(0)),
        );
        {
            for (phrase, page) in [
                (" What can I say? ", HelpPage::Commands),
                ("Show commands.", HelpPage::Commands),
                ("Покажи команды!", HelpPage::Commands),
                ("Show shortcuts", HelpPage::Shortcuts),
                ("Show guide.", HelpPage::Guide),
                ("Покажи руководство", HelpPage::Guide),
                ("Покажи сочетания клавиш.", HelpPage::Shortcuts),
            ] {
                for mode in [Mode::Command, Mode::Dictation, Mode::Question] {
                    jobs.send(Job {
                        generation: 0,
                        mode,
                        text: phrase.into(),
                        targets: None,
                    })
                    .unwrap();
                    let result = replies
                        .recv_timeout(Duration::from_secs(1))
                        .unwrap()
                        .result
                        .unwrap();
                    match (mode, result) {
                        (Mode::Command, Output::ShowHelp(actual)) => assert_eq!(actual, page),
                        (Mode::Dictation | Mode::Question, Output::Text(text)) => {
                            assert_eq!(text, phrase)
                        }
                        _ => panic!("Unexpected route for {mode:?}"),
                    }
                }
            }
        }
        for text in [
            "Don't show commands",
            "Show commands then open Mail",
            "Show commands in my document",
        ] {
            assert_eq!(HelpPage::spoken(text), None);
        }
    }
    #[test]
    fn voice_questions_keep_the_transcript_and_cannot_execute_spoken_mac_commands() {
        let root = tempfile::tempdir().unwrap();
        let (jobs, replies) = start(
            root.path().into(),
            Arc::new(AtomicU64::new(0)),
        );
        {
            jobs.send(Job {
                generation: 0,
                mode: Mode::Question,
                text: "Open Calculator. Explain how to implement one.".into(),
                targets: None,
            })
            .unwrap();
            match replies
                .recv_timeout(Duration::from_secs(1))
                .unwrap()
                .result
                .unwrap()
            {
                Output::Text(text) => {
                    assert_eq!(text, "Open Calculator. Explain how to implement one.")
                }
                _ => panic!("A voice question must be text, never a Mac action or a paste"),
            }
        }
    }
    #[test]
    fn raw_dictation_bypasses_all_models_and_preserves_words() {
        let root = tempfile::tempdir().unwrap();
        let (jobs, replies) = start(
            root.path().into(),
            Arc::new(AtomicU64::new(0)),
        );
        let text = "um Friday no wait Thursday";
        jobs.send(Job {
            generation: 0,
            mode: Mode::Dictation,
            text: text.into(),
            targets: None,
        })
        .unwrap();
        match replies
            .recv_timeout(Duration::from_secs(1))
            .unwrap()
            .result
            .unwrap()
        {
            Output::Text(result) => assert_eq!(result, text),
            _ => panic!("Raw dictation must never select an action"),
        }
    }
}
