//! Option + Right Command toggles a continuous, ordered session. Only speech chooses actions.
pub mod article;
mod plan;
pub(crate) mod workflow;
pub(crate) mod task;
use crate::{engine::Process, Control};
use base64::{engine::general_purpose::STANDARD, Engine};
use serde_json::{json, Value};
use std::{
    collections::VecDeque,
    process::Command,
    sync::{
        atomic::{AtomicU64, Ordering},
        mpsc, Arc,
    },
    time::Duration,
};
use tauri::Manager;

type Scene = mpsc::Receiver<Result<Process, String>>;

struct Recording {
    end: f64,
    samples: Vec<f32>,
    scene: Option<Scene>,
}

#[derive(Default)]
struct Session {
    article: article::Session,
    calculator: bool,
    glide: Option<Process>,
    learning: Option<workflow::Learning>,
    video: Option<Value>,
    recent: VecDeque<Value>,
    controls: Option<Value>,
}

pub struct Turn {
    session: Arc<std::sync::Mutex<Session>>,
    audio: Recording,
    pub text: String,
}

// Nemotron coalesces pending jobs for dictation, so give it just one Live
// utterance at a time. Recognition can run ahead of the single action lane.
#[derive(Default)]
pub struct Queue {
    session: Arc<std::sync::Mutex<Session>>,
    scene: Option<Scene>,
    audio: VecDeque<Recording>,
    decoding: bool,
    ready: VecDeque<Turn>,
    pub running: bool,
    pub chat: bool,
    pub activity: Option<&'static str>,
    active_turn: Option<Arc<AtomicU64>>,
    probing: Option<f64>,
    draft: Option<(f64, String)>,
}

impl Drop for Queue {
    fn drop(&mut self) {
        self.interrupt();
    }
}

fn correction(text: &str) -> Option<&str> {
    let mut rest = phrase(text);
    let mut found = false;
    loop {
        let (word, tail) = rest.split_once([' ', ',', '.', '!', ':']).unwrap_or((rest, ""));
        if !matches!(word.to_lowercase().as_str(), "wait" | "actually" | "подожди" | "погоди" | "точнее") {
            break;
        }
        found = true;
        rest = tail.trim_start_matches([' ', ',', '.', '!', ':']);
    }
    if rest.to_lowercase().starts_with("for ") { return None; }
    found.then_some(rest)
}

impl Queue {
    // A correction stops just the current worker. The microphone and subsequent
    // utterances still belong to the same Live generation.
    pub fn turn_token(&mut self, id: u64) -> Arc<AtomicU64> {
        let token = Arc::new(AtomicU64::new(id));
        self.active_turn = Some(token.clone());
        token
    }

    fn interrupt(&mut self) {
        self.ready.clear();
        if let Some(token) = self.active_turn.take() {
            token.store(0, Ordering::SeqCst);
        }
    }

    pub fn probe(&mut self, end: f64) -> bool {
        if self.decoding || !self.audio.is_empty() || self.probing.is_some() {
            return false;
        }
        self.draft = None;
        self.probing = Some(end);
        true
    }

    // Only a native utterance event can release text for execution. End is
    // the timestamp of the last voiced buffer, identical until speech resumes.
    pub fn hypothesis(&mut self, text: &str) -> Option<f64> {
        let end = self.probing.take()?;
        if !text.is_empty() {
            self.draft = Some((end, text.to_owned()));
        }
        Some(end)
    }

    pub fn cached(&mut self) -> Option<String> {
        let end = self.audio.front()?.end;
        self.draft.take().filter(|(at, _)| *at == end).map(|(_, text)| text)
    }

    pub fn waiting(&self) -> usize {
        self.audio.len() + self.ready.len()
    }

    pub fn speech_started(&mut self, id: u64, active: Arc<AtomicU64>) {
        self.scene = None;
        if self.running || self.waiting() != 0 {
            return;
        }
        // Only observe during a phrase. A queued follow-up must see what the
        // preceding command produced, so defer its observation until dispatch.
        let (send, rx) = mpsc::channel();
        std::thread::spawn(move || {
            let _ = send.send(screen(id, &active));
        });
        self.scene = Some(rx);
    }

    pub fn push(&mut self, samples: Vec<f32>, end: f64) -> bool {
        if self.waiting() >= 8 {
            return false;
        }
        self.audio.push_back(Recording {
            end,
            samples,
            scene: self.scene.take(),
        });
        true
    }

    pub fn next_audio(&mut self) -> Option<Vec<f32>> {
        if self.decoding || self.probing.is_some() {
            return None;
        }
        let audio = self.audio.front()?;
        self.decoding = true;
        Some(audio.samples.clone())
    }

    pub fn finish_audio(&mut self, app: &tauri::AppHandle, text: String) {
        let command = task::command(&text);
        if self.running && command == Some("pause") {
            self.pause(app);
        } else if stop(&text) || (self.running && command == Some("cancel")) {
            *self = Self::default();
            let _ = app.state::<crate::AppState>().tx.send(Control::StopAmbient);
        } else if let Some(replacement) = correction(&text) {
            self.interrupt();
            if self.running && !self.chat {
                app.state::<crate::companion::Desk>().pause.store(true, Ordering::SeqCst);
            }
            if replacement.is_empty() {
                if !self.running {
                    let _ = app.state::<crate::AppState>().tx.send(Control::LiveDone(
                        app.state::<crate::AppState>().generation.load(Ordering::SeqCst), Ok(Outcome::Interrupted)));
                }
                self.decoding = false;
                self.audio.pop_front();
            } else {
                if let Some(audio) = self.audio.front_mut() { audio.scene = None; }
                self.recognized(replacement.into());
            }
        } else {
            self.recognized(text);
        }
    }

    pub fn recognized(&mut self, text: String) {
        self.decoding = false;
        if let Some(audio) = self.audio.pop_front() {
            self.ready.push_back(Turn {
                audio,
                text,
                session: self.session.clone(),
            });
        }
    }

    pub fn pause(&mut self,app:&tauri::AppHandle){
        let desk=app.state::<crate::companion::Desk>();
        desk.pause.store(true,Ordering::SeqCst);
        self.ready.clear();
        self.audio.clear();
        self.draft = None;
        self.decoding=false;
        self.scene=None;
    }

    pub fn next_turn(&mut self) -> Option<Turn> {
        if self.running {
            return None;
        }
        let turn = self.ready.pop_front()?;
        self.running = true;
        self.activity = article::intent(phrase(&turn.text)).map(|task| match task {
            article::Task::Verify | article::Task::Current => "Live · Verifying",
            article::Task::Note => "Live · Saving",
            article::Task::Image => "Live · Cover",
            _ => "Live · Drafting",
        });
        Some(turn)
    }
}

fn phrase(text: &str) -> &str {
    crate::ambient::request(text)
        .unwrap_or(text)
        .trim()
        .trim_end_matches(['.', '!', '?'])
        .trim()
}

pub fn stop(text: &str) -> bool {
    matches!(
        phrase(text).to_lowercase().as_str(),
        "stop"
            | "stop listening"
            | "stop live"
            | "cancel"
            | "отмена"
            | "стоп"
            | "хватит слушать"
            | "перестань слушать"
    )
}

#[derive(Debug)]
pub enum Outcome {
    Interrupted,
    Assistant(String),
    Action(String),
    Answer(String),
}

pub fn assistant_route(text: &str) -> (crate::finish::Mode, &str) {
    for prefix in ["ask chat ", "спроси чат "] {
        if let Some(rest) = text
            .get(prefix.len()..)
            .filter(|_| text[..prefix.len()].to_lowercase() == prefix)
        {
            return (crate::finish::Mode::Question, rest.trim());
        }
    }
    (crate::finish::Mode::Command, text)
}

// Only recognizable question openings enter the read-only path. A rejected
// command, negation or unrelated utterance must not trigger image inference.
pub fn question(text: &str) -> bool {
    let clean = text.trim().to_lowercase();
    let phrase = clean.trim_start_matches(|c: char| !c.is_alphabetic());
    let first = phrase
        .split(|c: char| !c.is_alphabetic())
        .next()
        .unwrap_or("");
    let openers = [
        "what",
        "which",
        "where",
        "who",
        "why",
        "how",
        "when",
        "is",
        "are",
        "does",
        "describe",
        "explain",
        "что",
        "какой",
        "какая",
        "какое",
        "какие",
        "какого",
        "каким",
        "где",
        "кто",
        "почему",
        "зачем",
        "сколько",
        "как",
        "когда",
        "видишь",
        "опиши",
        "объясни",
        "есть",
    ];
    openers.contains(&first)
        || [
            "do you see",
            "can you see",
            "can you tell",
            "can you describe",
            "could you explain",
            "tell me what",
            "ты видишь",
            "можешь описать",
            "можешь объяснить",
            "скажи что",
        ]
        .iter()
        .any(|prefix| phrase.starts_with(prefix))
}

// Speech must independently authorize the same safe operation as the classifier.
// Never turn a screen label, a negation, or a second instruction into a command.
fn explicit(text: &str) -> Option<&'static str> {
    let clean = text.trim().trim_end_matches(['.', '!', '?']).to_lowercase();
    let phrase = clean.strip_prefix("please ").unwrap_or(&clean);
    Some(match phrase {
        "move this window to the left"
        | "move the window to the left"
        | "move window left"
        | "move window to the left"
        | "move the window left"
        | "move this window left"
        | "перемести окно влево"
        | "окно влево" => "left",
        "move this window to the right"
        | "move the window to the right"
        | "move window right"
        | "move window to the right"
        | "move the window right"
        | "move this window right"
        | "перемести окно вправо"
        | "окно вправо" => "right",
        "center this window"
        | "center the window"
        | "center window"
        | "окно по центру"
        | "поставь окно по центру" => "center",
        "maximize this window" | "maximize the window" | "maximize window" | "разверни окно" => {
            "maximize"
        }
        // Nemotron sometimes hears the unstressed ending as "прокруте".
        "scroll up" | "прокрути вверх" | "прокруте вверх" | "пролистай вверх" => "up",
        "scroll down" | "прокрути вниз" | "прокруте вниз" | "пролистай вниз" => "down",
        "focus search" | "focus the search field" | "открой поиск" => "search",
        _ => return None,
    })
}

fn allowed(action: &str, scene: &Value, decision: &Value) -> bool {
    decision["choice"] == action
        && decision["confidence"]
            .as_f64()
            .is_some_and(|v| (0.4..=1.).contains(&v))
        && scene["actions"]
            .as_array()
            .is_some_and(|list| list.contains(&json!(action)))
}

pub fn quick(text: &str) -> bool {
    let words = phrase(text);
    stop(words) || matches!(task::command(words), Some("pause" | "cancel"))
        || matches!(words.to_lowercase().as_str(), "wait" | "подожди" | "погоди" | "the other tab" | "другую вкладку")
        || explicit(words).is_some()
}

pub fn start(id: u64, generation: Arc<AtomicU64>, app: tauri::AppHandle, turn: Turn) {
    app.state::<crate::companion::Desk>().pause.store(false,Ordering::SeqCst);
    std::thread::spawn(move || {
        // Retiring a cancelled worker may overlap the next activation. Keep
        // its final checkpoint from overwriting a newer task.
        static LANE:std::sync::Mutex<()>=std::sync::Mutex::new(());
        let _lane=LANE.lock().unwrap_or_else(|e| e.into_inner());
        if generation.load(Ordering::SeqCst) != id {
            let _ = app.state::<crate::AppState>().tx.send(Control::LiveDone(id, Ok(Outcome::Interrupted)));
            return;
        }
        let mut task=task::Task::new(task::path(&app));
        let started = std::time::Instant::now();
        let session = turn.session.clone();
        let mut result = run(id, &generation, turn, &app,&mut task);
        if generation.load(Ordering::SeqCst) != id { result = Err("Interrupted".into()); }
        if matches!(&result, Ok(Outcome::Action(_))) {
            crate::diagnostic(&app, &format!("Live action dispatch_to_receipt_ms={}", started.elapsed().as_millis()));
        }
        if let Err(error)=task.finish(matches!(&result,Ok(Outcome::Answer(_))),result.is_ok()){
            result=Err(error);
        }
        if task.record.total > 0 && (result.is_err() || task.paused) {
            if let Ok(mut session) = session.lock() {
                if session.learning.take().is_some() {
                    if let Err(reason) = &mut result {reason.push_str(" Learning cancelled.");}
                }
            }
        }
        if task.paused {result=Ok(Outcome::Answer(task.record.summary()));}
        if task.record.total>0 {
            crate::diagnostic(&app,&format!("Live task verified={}/{} repairs={} model_requests={}",
                task.record.completed.len(),task.record.total,task.record.replans,task.record.calls));
        }
        if let Err(reason)=&mut result {
            let completed=task.record.completed.len();
            if completed>0 && completed<task.record.total {
                *reason=format!("{completed}/{} verified · {reason}",task.record.total);
            }
        }
        if generation.load(Ordering::SeqCst) != id { result = Ok(Outcome::Interrupted); }
        let _ = app.state::<crate::AppState>().tx.send(Control::LiveDone(id, result));
    });
}

fn screen(id: u64, active: &AtomicU64) -> Result<Process, String> {
    if active.load(Ordering::SeqCst) != id {
        return Err("Cancelled".into());
    }
    Ok(observer(id, active, false)?.0)
}

fn observer(id: u64, active: &AtomicU64, tools: bool) -> Result<(Process, Value), String> {
    let mut native = Command::new(
        std::env::current_exe()
            .map_err(|e| e.to_string())?
            .with_file_name("whisperpunk-actions"),
    );
    native.arg("--live");
    if tools {
        native.arg("--tools");
    }
    let mut screen = Process::start_command(native)?;
    let ready = screen.request(json!("begin"), id, active, Duration::from_secs(8))?;
    if ready["ready"] != true {
        return Err("No live window available".into());
    }
    Ok((screen, ready))
}

fn run(id: u64, active: &AtomicU64, turn: Turn, app: &tauri::AppHandle, task:&mut task::Task) -> Result<Outcome, String> {
    let Recording {
        end,
        samples,
        scene,
    } = turn.audio;
    let text = phrase(&turn.text);
    let seconds = samples.len() as f64 / 16_000.0;
    // Both clocks are native systemUptime. Keep only durations, never speech or titles.
    let mut first_verified = false;
    let mut timing = |event: &Value| {
        if let Some(at) = event["uptime"].as_f64().filter(|&at| !first_verified && at >= end) {
            first_verified = true;
            crate::diagnostic(app, &format!("Live speech_end_to_first_verified_ms={:.0}", 1000.0 * (at - end)));
        }
    };
    if text.is_empty() {
        return Err("No speech recognized.".into());
    }
    if let Some(verb)=task::command(text) {
        if let Some(status)=task.control(verb)? {return Ok(Outcome::Answer(status))}
    }
    // Resolve follow-ups at execution time, after earlier queued actions have finished.
    let mut session = turn
        .session
        .lock()
        .map_err(|_| "Restart Live to clear session context.")?;
    let workflow = workflow::command(text, &task::path(app).with_file_name("live-workflows.json"),
        &mut session.learning, |name| crate::companion::permit(app, id, "delete", &format!("Delete workflow {name}")))?;
    let replay = match workflow {
        Some(workflow::Reply::Changed(msg)) => {
            use tauri::Emitter;
            let _ = app.emit_to("workflows", "live-workflows-changed", ());
            return Ok(Outcome::Answer(msg));
        }
        Some(workflow::Reply::Message(msg)) => return Ok(Outcome::Answer(msg)),
        Some(workflow::Reply::Run(plan, expansion)) => Some((plan, expansion)),
        None => None,
    };
    let previous_video = session.video.take();
    let calculator = std::mem::take(&mut session.calculator);
    if crate::finish::HelpPage::spoken(text).is_some() {
        return Ok(Outcome::Assistant(text.into()));
    }
    if assistant_route(text).0 == crate::finish::Mode::Question {
        crate::companion::permit(app,id,"write","Send to the selected chat provider")?;
        return Ok(Outcome::Assistant(text.into()));
    }
    if let Some(task) = article::intent(text) {
        if !matches!(task,article::Task::Review) {
            crate::companion::permit(app,id,"write",match task {
                article::Task::Note => "Save article and report links to Notes",
                article::Task::Verify | article::Task::Current => "Submit this article to Reality Check",
                _ => "Prepare a LinkedIn draft or cover",
            })?;
        }
        return session.article.handle(task, scene, app, id, active);
    }
    let parsed = plan::parse_in_context(text, calculator);
    let controls = session.controls.take();
    let action = explicit(text);
    let mut tools = None;
    let mut binding = None;
    // Keep direct commands fast. Resolve conversational requests against the actual
    // foreground app and the last completed turns, never against queued speech.
    let mut expansion=Value::Null;
    let replaying = replay.is_some();
    let plan = if let Some((recipe, saved)) = replay {
        expansion = saved;
        tools = Some(observer(id,active,true)?.0);
        Some(recipe)
    } else if task.resumed {
        tools=Some(observer(id,active,true)?.0);
        Some(task.remaining()?)
    } else if let Ok(Some(p)) = parsed {
        if matches!(p.steps.first(), Some(plan::Step::Focus(_))) {
            tools = Some(observer(id, active, true)?.0);
        }
        Some(p)
    } else if question(text) || action.is_some() {
        parsed?
    } else {
        #[cfg(target_os = "macos")]
        if crate::ambient::tab_preview(text).is_some() || crate::launcher::voice_tool(text).is_some()
            || crate::finish::memory_text(text).is_some()
        {
            return Ok(Outcome::Assistant(text.into()));
        }
        let (mut native, state) = observer(id, active, true)?;
        let mut switched = None;
        let reply = crate::engine::studio_process("live_plan")?.stream_plan(
            json!({"text":text, "state":state, "history":session.recent,
                   "choices":controls.as_ref().map(|v| &v["choices"])}),
            id, active, task.deadline, &mut |event| {
                if task::Record::load(&task::path(app))?.pending.is_some() {
                    return Err("Say “resume task” or “cancel task” first.".into());
                }
                let bundle = event["focus"].as_str().ok_or("Invalid first step.")?;
                if switched.is_some() || !state["apps"][bundle].is_string() ||
                    app.state::<crate::companion::Desk>().pause.load(Ordering::SeqCst) {
                    return Err("Interrupted before app switch.".into());
                }
                let result = native.live_steps(json!({"lead":bundle}), id, active, task.deadline,
                    &mut |step| crate::companion::checkpoint(app,id,step))?;
                if result["verified"] != true || result["app"] != bundle {
                    return Err("Focus not verified.".into());
                }
                timing(&result);
                switched = Some(bundle.to_string());
                Ok(json!("continue"))
            },
        ).map_err(|e| if switched.is_some() {
            "App switched. Remaining steps could not be verified.".to_string()
        } else {e})?;
        task.record.replans=usize::from(reply["replanned"]==true);
        task.record.calls=1+task.record.replans;
        expansion=reply["expansion"].clone();
        if reply["plan"].is_null() {
            parsed?;
            return Ok(Outcome::Assistant(text.into()));
        }
        if reply["reference"] == true {
            binding = Some(controls.ok_or("Ask what you can click first.")?);
        }
        tools = Some(native);
        Some(serde_json::from_value::<plan::Plan>(reply["plan"].clone())
            .map_err(|_| "Invalid Live plan. No action taken.")?)
    };
    if let Some(p) = &plan {
        session.article.begin(p);
    }
    let fresh = scene.is_none();
    let mut screen = match (tools, scene) {
        (Some(native), _) => native,
        (_, Some(rx)) => rx.recv().map_err(|_| "Window observation stopped.")??,
        (_, None) => screen(id, active)?,
    };
    let mut learned = None;
    if plan.is_some() || question(text) {
        let mut clip =
            if let Some(plan) = plan {
                let mut request = if task.resumed { json!(plan) } else { session.article.request(&plan, app)? };
                request["expansion"]=expansion.clone();
                if matches!(plan.steps.as_slice(), [plan::Step::Page { kind, .. }] if kind == "close_video") {
                    request["expected"] = previous_video.ok_or("Which tab? Say “Close the current tab”.")?;
                }
                if let Some(previous) = binding {
                    request["reference"] = previous;
                }
                request["interactive"] = json!(true);
                task.begin(&mut request,&plan)?;
                task.check_time()?;
                let desk=app.state::<crate::companion::Desk>();
                let mut inferred = false;
                let result = screen
                .live_steps(json!({"plan": request}), id, active, task.deadline, &mut |mut event| {
                    if active.load(Ordering::SeqCst) != id {return Err("Interrupted".into());}
                    task.check_time()?;
                    if event.get("start_step").is_some() || event.get("verified_step").is_some() {
                        task.observe(&event)?;
                        timing(&event);
                        if desk.pause.load(Ordering::SeqCst) {task.pause()?;}
                        return Ok(json!("continue"));
                    }
                    if desk.pause.load(Ordering::SeqCst) { task.pause()?; }
                    if event.get("options").is_some() {
                        if replaying { return Err("Workflow target changed. Stopped before guessing.".into()); }
                        inferred = true;
                        let timeout = task.model_call()?;
                        task.record.replans+=1;
                        event["instruction"] = json!(text);
                        return crate::engine::studio_process("live_resolve")?.request(
                            event, id, active, timeout);
                    }
                    let inspection=event["inspect"]==true;
                    event["pausable"]=json!(task.record.pending.is_some());
                    event["remaining"]=json!(task.limit(30)?.as_secs());
                    let reply=crate::companion::checkpoint(app,id,event);
                    if active.load(Ordering::SeqCst) != id {return Err("Interrupted".into());}
                    if desk.pause.load(Ordering::SeqCst) {task.pause()?;}
                    let reply=reply?;
                    if !inspection {task.dispatch()?;}
                    Ok(reply)
                })
                .map_err(|error| {
                    if error != crate::engine::REQUEST_TIMEOUT {
                        return error;
                    }
                    if plan
                        .steps
                        .iter()
                        .any(|step| matches!(step, plan::Step::Tab(_) | plan::Step::OtherTab(_) | plan::Step::Find(_)))
                    {
                        "Browser timed out. Check Automation permission for Selflayer and retry."
                            .into()
                    } else {
                        "The app didn’t respond in time. Check the window and retry.".into()
                    }
                })?;
                task.assess(&result)?;
                if let Some(draft) = &mut session.learning {
                    if task.resumed || request.get("reference").is_some() || inferred {
                        session.learning = None;
                        return Err("Action completed. Learning stopped because the target wasn't exact.".into());
                    }
                    learned = Some(draft.record(&plan, &expansion, result["app"].as_str().unwrap_or_default())
                        .map_err(|e| format!("Action completed. {e}"))?);
                }

                if let Some(target) = result.get("target") {
                    session.article.select(target.clone());
                }
                if let Some(message) = result["message"].as_str() {
                    session.video = result.get("video").cloned();
                    session.calculator = plan.calculator();
                    session.controls = result.get("controls").cloned();
                    if session.recent.len() == 4 {
                        session.recent.pop_front();
                    }
                    session.recent.push_back(json!({
                        "verified":task.record.completed,
                        "request":text.chars().take(180).collect::<String>(),
                        "app":result["app"], "origin":result["origin"],
                        "result":message.chars().take(240).collect::<String>(),
                    }));
                    return Ok(Outcome::Action(learned.unwrap_or_else(|| message.into())));
                }
                result
            } else {
                screen.request(
                    json!({"end":end, "duration":seconds, "question":true, "fresh":fresh}),
                    id,
                    active,
                    Duration::from_secs(3),
                )?
            };
        drop(screen);
        if !matches!(clip["frames"].as_array().map(Vec::len), Some(1 | 4)) {
            return Err("Screen clip unavailable.".into());
        }
        if active.load(Ordering::SeqCst) != id {
            return Err("Cancelled".into());
        }
        if samples.len() > 194_000 {
            return Err("For screen questions, ask in under 11 seconds. Longer commands are supported.".into());
        }
        let pcm: Vec<u8> = samples
            .into_iter()
            .flat_map(|v| ((v.clamp(-1., 1.) * i16::MAX as f32) as i16).to_le_bytes())
            .collect();
        clip["pcm16"] = json!(STANDARD.encode(pcm));
        clip["russian"] = json!(text.chars().any(|c| ('А'..='я').contains(&c)));
        // Wait cancellably before sending a clip larger than the pipe buffer.
        let mut omni = crate::engine::mlx_process("omni_live.py", "--live")?;
        if omni.request(json!("begin"), id, active, task.limit(15)?)?["ready"] != true {
            return Err("Omni could not start.".into());
        }
        let reply = omni.request(clip, id, active, task.limit(25)?)?;
        return reply["answer"]
            .as_str()
            .map(str::trim)
            .filter(|s| !s.is_empty())
            .map(|s| Outcome::Answer(learned.map_or_else(|| s.to_owned(), |hint| format!("{s} · {hint}"))))
            .ok_or_else(|| "Omni returned no answer. Try a shorter question.".into());
    }

    let Some(action) = explicit(text) else {
        return Ok(Outcome::Assistant(text.into()));
    };
    let mut scene = screen.request(
        json!({"end":end,"duration":seconds,"fresh":fresh || matches!(action, "up"|"down"|"search")}),
        id,
        active,
        Duration::from_secs(2),
    )?;
    if !scene["actions"]
        .as_array()
        .is_some_and(|a| a.contains(&json!(action)))
    {
        return Err("That control is unavailable or ambiguous in this window.".into());
    }
    // Exact navigation is already authorized by speech and the current AX scene.
    // Layout changes still require the independent decision and the permission gate.
    if !matches!(action, "up" | "down" | "search") {
        scene["text"] = json!(text);
        if session.glide.as_mut().is_none_or(|p| p.exited()) {
            session.glide = Some(crate::engine::mlx_process("glide_mlx.py", "--live")?);
        }
        let decision = session.glide.as_mut().unwrap()
            .request(scene.clone(), id, active, Duration::from_secs(8))
            .map_err(|_| {
                session.glide = None;
                "Local GLiDE unavailable. No action taken."
            })?;
        if !allowed(action, &scene, &decision) {
            return Err("Uncertain command. No action taken.".into());
        }
    }
    if active.load(Ordering::SeqCst) != id || screen.exited() {
        return Err("Cancelled".into());
    }
    let result = screen.live_steps(json!({"action":action,"interactive":true}), id, active, task.deadline,
        &mut |event|crate::companion::checkpoint(app,id,event))?;
    timing(&result);
    if let Some(draft) = &mut session.learning {
        if result["message"].as_str().is_none_or(|s| s.is_empty() || s.ends_with("effect unverified")) {
            return Err("No verified action to learn.".into());
        }
        let plan = plan::Plan{steps:vec![plan::Step::Window(action.into())], read:false};
        return draft.record(&plan, &Value::Null, result["app"].as_str().unwrap_or_default()).map(Outcome::Action);
    }
    result["message"]
        .as_str()
        .map(|s| Outcome::Action(s.to_owned()))
        .ok_or_else(|| "Action not verified".into())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn redirect_retires_only_the_active_turn() {
        assert_eq!(correction("Wait, actually, the other tab."), Some("the other tab"));
        assert_eq!(correction("Подожди, другую вкладку!"), Some("другую вкладку"));
        assert_eq!(correction("Wait for the other tab"), None);
        assert_eq!(correction("Don't wait"), None);
        assert!(matches!(plan::parse("the other tab").unwrap().unwrap().steps.as_slice(), [plan::Step::OtherTab(true)]));
        let mut queue = Queue::default();
        let token = queue.turn_token(81);
        queue.push(vec![1.], 1.);
        queue.recognized("scroll up".into());
        queue.interrupt();
        assert_eq!(token.load(Ordering::SeqCst), 0);
        assert_eq!(queue.waiting(), 0);
        let next = queue.turn_token(81);
        assert_eq!(next.load(Ordering::SeqCst), 81);
        drop(queue);
        assert_eq!(next.load(Ordering::SeqCst), 0);
    }

    #[test]
    fn tentative_text_never_executes_before_a_matching_endpoint() {
        let mut q = Queue::default();
        assert!(q.probe(1.));
        assert_eq!(q.hypothesis("scroll down"), Some(1.));
        assert!(q.next_turn().is_none());
        assert!(q.push(vec![1.], 2.));
        assert!(q.cached().is_none());
        assert!(q.next_audio().is_some());
        assert!(!q.probe(3.));
        q.recognized("scroll down to sources".into());
        assert_eq!(q.next_turn().unwrap().text, "scroll down to sources");
        assert!(q.probe(4.));
        assert!(q.push(vec![1.], 4.));
        assert!(q.next_audio().is_none());
        q.hypothesis("прокрути вниз");
        assert_eq!(q.cached().unwrap(), "прокрути вниз");
        assert!(quick("Scroll down.") && quick("Пролистай вверх"));
        assert!(!quick("Scroll down and click") && !quick("Don't scroll down"));
    }

    #[test]
    fn decodes_in_order_while_a_prior_action_runs() {
        let mut q = Queue::default();
        for i in 1..=3 {
            assert!(q.push(vec![i as f32], i as f64));
        }
        assert_eq!(q.next_audio().unwrap(), vec![1.]);
        assert!(q.next_audio().is_none());
        q.recognized("open chrome".into());
        assert_eq!(q.next_turn().unwrap().text, "open chrome");
        for i in 2..=3 {
            assert_eq!(q.next_audio().unwrap(), vec![i as f32]);
            q.recognized(format!("tab {i}"));
            assert!(q.next_turn().is_none());
        }
        for i in 2..=3 {
            q.running = false;
            let t = q.next_turn().unwrap();
            assert_eq!(t.text, format!("tab {i}"));
            assert_eq!(t.audio.end, i as f64);
            assert!(t.audio.scene.is_none());
        }
        assert_eq!(q.waiting(), 0);
    }

    #[test]
    fn session_stop_is_explicit_and_queue_is_bounded() {
        let mut q = Queue::default();
        for _ in 0..8 {
            assert!(q.push(vec![1.], 1.));
        }
        assert!(!q.push(vec![2.], 2.));
        assert!(stop("Selfie, stop listening."));
        assert!(stop("Перестань слушать!"));
        assert!(!stop("What does stop listening mean?"));
        assert!(!stop("Click Cancel"));
    }

    #[test]
    fn chat_needs_an_explicit_voice_request() {
        use crate::finish::Mode;
        assert_eq!(
            assistant_route("Ask chat what is 5?"),
            (Mode::Question, "what is 5?")
        );
        assert_eq!(
            assistant_route("Спроси чат как дела"),
            (Mode::Question, "как дела")
        );
        for text in [
            "remember this",
            "open calculator",
            "не спрашивай чат",
            "What's on screen?",
        ] {
            assert_eq!(assistant_route(text).0, Mode::Command);
        }
    }
    #[test]
    fn questions_are_read_only() {
        for text in [
            "What's on screen?",
            "Which button is blue?",
            "What if I say scroll down?",
            "Какого цвета квадрат?",
            "Что на экране?",
            "Где поиск",
        ] {
            assert!(question(text));
            assert_eq!(explicit(text), None);
        }
        for text in [
            "",
            "Cancel",
            "отмена",
            "Do not scroll up",
            "не прокручивай вниз",
            "scroll up then scroll down",
            "delete everything",
            "remember this",
        ] {
            assert!(!question(text));
        }
    }
    #[test]
    fn bilingual_single_commands_only() {
        for (phrase, expected) in [
            ("Move this window to the left.", "left"),
            ("Перемести окно вправо!", "right"),
            ("Please center this window", "center"),
            ("Разверни окно", "maximize"),
            ("Scroll down", "down"),
            ("Прокрути вверх", "up"),
            ("Прокруте вверх.", "up"),
            ("Прокруте вниз", "down"),
            ("Focus search", "search"),
        ] {
            assert!(!question(phrase));
            assert_eq!(explicit(phrase), Some(expected));
        }
        for text in [
            "do not scroll up",
            "не прокрути вверх",
            "не прокруте вниз",
            "send it",
            "delete",
            "scroll up then scroll down",
            "what if I say move window left",
            "click buy",
            "remember scroll down",
            "",
        ] {
            assert_eq!(explicit(text), None);
        }
    }
    #[test]
    fn require_grounding_agreement_and_confidence() {
        let scene = json!({"actions":["left","right"]});
        let answer = json!({"choice":"left","confidence":0.99});
        assert!(allowed("left", &scene, &answer));
        assert!(!allowed("right", &scene, &answer));
        assert!(!allowed("left", &json!({"actions":["right"]}), &answer));
        for bad in [
            json!({"choice":"left","confidence":0.2}),
            json!({"choice":"left","confidence":2}),
            Value::Null,
        ] {
            assert!(!allowed("left", &scene, &bad));
        }
    }
}
