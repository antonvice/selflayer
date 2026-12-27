//! Private access to the desktop's 4B engine for brief Hermes replies and bounded mail triage.
use super::ChatState;
use crate::{AppState, RuntimeDirectory};
use serde::Deserialize;
use serde_json::{json, Value};
use std::{
    fs::{self, File},
    io,
    os::unix::fs::{DirBuilderExt, FileTypeExt, OpenOptionsExt, PermissionsExt},
    path::{Path, PathBuf},
    sync::{
        Arc,
    },
    time::Duration,
};
use tauri::{AppHandle, Manager};
use tokio::{
    io::{AsyncReadExt, AsyncWriteExt},
    net::{UnixListener, UnixStream},
    sync::Semaphore,
    time::timeout,
};

const SYSTEM: &str = "Answer in the user's language. Use at most 20 words for a one-sentence explanation. Be precise and direct.";
const MAIL_SYSTEM: &str = include_str!("../../../scripts/recipes/mail-priority.txt");
const MAX_REQUEST: u64 = 20_480;

pub fn enabled(root: &Path) -> bool {
    !root.join("EngineBridge/use-hermes-model").exists()
}

fn directory(root: &Path) -> io::Result<PathBuf> {
    let dir = root.join("EngineBridge");
    fs::DirBuilder::new()
        .recursive(true)
        .mode(0o700)
        .create(&dir)?;
    let info = dir.symlink_metadata()?;
    if !info.is_dir() || info.permissions().mode() & 0o077 != 0 {
        return Err(io::Error::new(
            io::ErrorKind::PermissionDenied,
            "Engine bridge directory must be private",
        ));
    }
    Ok(dir)
}

pub fn set_enabled(root: &Path, enable: bool) -> io::Result<()> {
    let path = directory(root)?.join("use-hermes-model");
    if enable {
        match fs::remove_file(path) {
            Err(e) if e.kind() == io::ErrorKind::NotFound => Ok(()),
            result => result,
        }
    } else {
        File::options()
            .write(true)
            .create(true)
            .truncate(false)
            .mode(0o600)
            .open(path)
            .map(drop)
    }
}

struct Binding {
    path: PathBuf,
    _lock: File,
    listener: UnixListener,
}

impl Binding {
    fn open(root: &Path) -> io::Result<Self> {
        let dir = directory(root)?;
        let lock = File::options()
            .read(true)
            .write(true)
            .create(true)
            .truncate(false)
            .mode(0o600)
            .open(dir.join("owner.lock"))?;
        lock.try_lock().map_err(io::Error::from)?;
        let path = dir.join("quick.sock");
        match path.symlink_metadata() {
            Ok(meta) if meta.file_type().is_socket() => fs::remove_file(&path)?,
            Ok(_) => {
                return Err(io::Error::new(
                    io::ErrorKind::AlreadyExists,
                    "Unexpected bridge entry",
                ))
            }
            Err(e) if e.kind() == io::ErrorKind::NotFound => (),
            Err(e) => return Err(e),
        }
        let listener = UnixListener::bind(&path)?;
        fs::set_permissions(&path, fs::Permissions::from_mode(0o600))?;
        Ok(Self {
            path,
            _lock: lock,
            listener,
        })
    }
}

impl Drop for Binding {
    fn drop(&mut self) {
        let _ = fs::remove_file(&self.path);
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Request {
    version: u8,
    question: Option<String>,
    mail: Option<Vec<String>>,
}

#[derive(Debug, PartialEq)]
enum Input {
    Question(String),
    Mail(Vec<String>),
}

fn parse(bytes: &[u8]) -> Option<Input> {
    let request: Request = serde_json::from_slice(bytes).ok()?;
    if request.version != 1 {
        return None;
    }
    match (request.question, request.mail) {
        (Some(text), None) => {
            let text = text.trim();
            (!text.is_empty() && text.chars().count() <= 350 && !text.chars().any(char::is_control))
                .then(|| Input::Question(text.to_owned()))
        }
        (None, Some(batch))
            if (1..=2).contains(&batch.len())
                && batch
                    .iter()
                    .all(|s| !s.trim().is_empty() && s.chars().count() <= 1600) =>
        {
            Some(Input::Mail(batch))
        }
        _ => None,
    }
}

fn mail_indexes(text: &str, count: usize) -> Option<Vec<usize>> {
    #[derive(Deserialize)]
    #[serde(deny_unknown_fields)]
    struct Answer {
        important: Vec<usize>,
    }
    let indexes = serde_json::from_str::<Answer>(text).ok()?.important;
    indexes
        .iter()
        .enumerate()
        .all(|(i, n)| *n < count && !indexes[..i].contains(n))
        .then_some(indexes)
}

fn background_blocker(app: &AppHandle, chat: &ChatState) -> Option<&'static str> {
    #[cfg(target_os = "macos")]
    if crate::memory_pressure::background_limit(app).is_some() {
        return Some("pressure");
    }
    let state = app.state::<AppState>();
    let phase = state.status.lock().unwrap_or_else(|e| e.into_inner());
    let busy = !matches!(phase.phase.as_str(), "idle" | "success" | "error")
        || chat
            .active
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .is_some();
    busy.then_some("busy")
}

async fn complete(app: &AppHandle, input: &Input) -> Result<Value, &'static str> {
    let (system, prompt, tokens) = match input {
        Input::Question(text) => (format!("{}\n{SYSTEM}", super::workbench::soul(app).map_err(|_| "unavailable")?), text.clone(), 128),
        Input::Mail(batch) => (MAIL_SYSTEM.trim().to_owned(), json!(batch).to_string(), 64),
    };
    let mut body = json!({"model":super::STUDIO_COMPACT,"messages":[{"role":"system","content":system},{"role":"user","content":prompt}],
        "max_tokens":tokens,"temperature":0.1,"seed":42,"stream":false,"reasoning_effort":"none",
        "chat_template_kwargs":{"enable_thinking":false}});
    if let Input::Mail(batch) = input {
        body["response_format"] = json!({"type":"json_schema","json_schema":{"name":"important_mail","schema":{
            "type":"object","properties":{"important":{"type":"array","items":{"type":"integer","enum":(0..batch.len()).collect::<Vec<_>>()},
            "maxItems":batch.len()}},"required":["important"],"additionalProperties":false}}});
    }
    let result: Value = super::studio_post().await.map_err(|_| "unavailable")?
        .json(&body)
        .send()
        .await
        .map_err(|_| "interrupted")?
        .error_for_status()
        .map_err(|_| "interrupted")?
        .json()
        .await
        .map_err(|_| "interrupted")?;
    let choice = &result["choices"][0];
    let answer = choice["message"]["content"]
        .as_str()
        .map(str::trim)
        .filter(|s| !s.is_empty() && s.len() <= 4096)
        .ok_or("interrupted")?;
    let mut response = json!({"version":1,"model":super::STUDIO_COMPACT,"usage":result["usage"]});
    match input {
        Input::Question(_) => {
            response["text"] = json!(answer);
            response["finish"] = json!(choice["finish_reason"].as_str().unwrap_or("stop"));
        }
        Input::Mail(batch) => {
            response["important"] = json!(mail_indexes(answer, batch.len()).ok_or("interrupted")?);
        }
    }
    Ok(response)
}

// Calendar requests use the private owner socket but never enter inference.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Agenda {
    version: u8,
    client: String,
    calendar: String,
}
impl Agenda {
    fn authorized(&self, grants: &Path) -> bool {
        self.version == 1 && matches!(self.calendar.as_str(), "today"|"tomorrow"|"week")
            && self.client.strip_prefix("hermes-telegram-").is_some_and(|id| {
                (1..=20).contains(&id.len()) && id.bytes().all(|b|b.is_ascii_digit())
            })
            && grants.join(format!("{}.json",self.client)).is_file()
            && grants.join(format!("{}.calendar",self.client)).is_file()
    }
}

async fn serve(
    app: &AppHandle,
    stream: &mut UnixStream,
) -> Result<Value, &'static str> {
    let mut bytes = Vec::new();
    let n = timeout(
        Duration::from_secs(2),
        (&mut *stream).take(MAX_REQUEST + 1).read_to_end(&mut bytes),
    )
    .await
    .map_err(|_| "invalid")?
    .map_err(|_| "invalid")?;
    if n as u64 <= MAX_REQUEST {
        if let Ok(q) = serde_json::from_slice::<Agenda>(&bytes) {
            let grants = app.path().home_dir().map_err(|_|"disabled")?.join("Library/Application Support/Selflayer/Brain/grants");
            if !q.authorized(&grants) { return Err("disabled"); }
            return tauri::async_runtime::spawn_blocking(move || {
                crate::mac_actions::helper_request(json!({"kind":"launcher_calendar","query":"","agenda":q.calendar,"authorize":false}),
                    0,&std::sync::atomic::AtomicU64::new(0),Duration::from_secs(6))
            }).await.map_err(|_|"unavailable")?.map_err(|_|"unavailable");
        }
    }
    let input = parse(&bytes)
        .filter(|_| n as u64 <= MAX_REQUEST)
        .ok_or("invalid")?;
    let (kind, deadline) = match &input {
        Input::Question(_) => ("quick", 30),
        Input::Mail(_) => ("mail", 75),
    };
    if matches!(input, Input::Question(_)) && !enabled(&app.state::<RuntimeDirectory>().0) {
        return Err("disabled");
    }
    let chat = app.state::<ChatState>();
    let guard = chat.measuring.try_lock().map_err(|_| "busy")?;
    if let Some(reason) = background_blocker(app, &chat) {
        return Err(reason);
    }
    let pending = async {
        let inference = complete(app, &input);
        tokio::pin!(inference);
        loop {
            tokio::select! {
                value=&mut inference => return value,
                _=tokio::time::sleep(Duration::from_millis(200)) => {
                    if let Some(reason)=background_blocker(app,&chat) {return Err(reason);}
                }
            }
        }
    };
    let started = std::time::Instant::now();
    let result = timeout(Duration::from_secs(deadline), pending)
        .await
        .unwrap_or(Err("timeout"));
    drop(guard);
    if let Ok(value) = &result {
        crate::diagnostic(
            app,
            &format!(
                "compact-4b finished kind={kind} elapsed_ms={} input_tokens={} output_tokens={}",
                started.elapsed().as_millis(),
                value["usage"]["prompt_tokens"],
                value["usage"]["completion_tokens"]
            ),
        );
    }
    result
}

pub fn start(app: &AppHandle, root: PathBuf) {
    let app = app.clone();
    tauri::async_runtime::spawn(async move {
        let binding = match Binding::open(&root) {
            Ok(b) => b,
            Err(e) => {
                crate::diagnostic(
                    &app,
                    &format!("Local compact engine bridge unavailable: {}", e.kind()),
                );
                return;
            }
        };
        let slot = Arc::new(Semaphore::new(1));
        while let Ok((mut stream, _)) = binding.listener.accept().await {
            let slot = slot.clone().try_acquire_owned();
            let app = app.clone();
            tauri::async_runtime::spawn(async move {
                let result = match slot {
                    Ok(_permit) => serve(&app, &mut stream).await,
                    Err(_) => Err("busy"),
                };
                let value = result.unwrap_or_else(|code| json!({"version":1,"error":code}));
                let _ = timeout(
                    Duration::from_secs(2),
                    stream.write_all(value.to_string().as_bytes()),
                )
                .await;
            });
        }
    });
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn calendar_requires_separate_owner_permission_and_bounded_range() {
        let dir = tempfile::tempdir().unwrap();
        let mut q = Agenda { version:1, client:"hermes-telegram-123".into(), calendar:"today".into() };
        fs::write(dir.path().join("hermes-telegram-123.json"),"{}").unwrap();
        assert!(!q.authorized(dir.path()));
        fs::write(dir.path().join("hermes-telegram-123.calendar"),"").unwrap();
        assert!(q.authorized(dir.path()));
        q.calendar="all".into();
        assert!(!q.authorized(dir.path()));
        q.calendar="today".into();
        q.client.push_str("/../123");
        assert!(!q.authorized(dir.path()));
    }

    #[test]
    fn accepts_only_short_versioned_text() {
        let bytes = |q: &str| serde_json::to_vec(&json!({"version":1,"question":q})).unwrap();
        assert_eq!(
            parse(&bytes("  объясни поиск  ")),
            Some(Input::Question("объясни поиск".into()))
        );
        for q in ["", "a\nb", &"я".repeat(351)] {
            assert!(parse(&bytes(q)).is_none());
        }
        assert!(parse(br#"{"version":2,"question":"hello"}"#).is_none());
        assert!(parse(br#"{"version":1,"question":"hello","tools":[]}"#).is_none());
    }
    #[test]
    fn mail_batch_and_result_are_bounded() {
        let batch = |v: Value| parse(&serde_json::to_vec(&json!({"version":1,"mail":v})).unwrap());
        assert!(matches!(batch(json!(["a", "b"])), Some(Input::Mail(_))));
        for invalid in [
            json!([]),
            json!(["a", "b", "c"]),
            json!([" "]),
            json!(["я".repeat(1601)]),
        ] {
            assert!(batch(invalid).is_none());
        }
        assert!(parse(br#"{"version":1,"question":"hi","mail":["a"]}"#).is_none());
        assert_eq!(mail_indexes(r#"{"important":[1]}"#, 2), Some(vec![1]));
        for invalid in [
            r#"{"important":[2]}"#,
            r#"{"important":[1,1]}"#,
            r#"{"important":[false]}"#,
            r#"{"important":[],"tools":[]}"#,
        ] {
            assert_eq!(mail_indexes(invalid, 2), None);
        }
    }
    #[tokio::test]
    async fn private_owner_socket_rebinds_after_exit_and_keeps_preference() {
        let tmp = tempfile::tempdir().unwrap();
        let first = Binding::open(tmp.path()).unwrap();
        assert_eq!(
            first.path.metadata().unwrap().permissions().mode() & 0o777,
            0o600
        );
        assert!(Binding::open(tmp.path()).is_err());
        assert!(UnixStream::connect(&first.path).await.is_ok());
        drop(first);
        let again = Binding::open(tmp.path()).unwrap();
        assert!(enabled(tmp.path()));
        set_enabled(tmp.path(), false).unwrap();
        assert!(!enabled(tmp.path()));
        set_enabled(tmp.path(), true).unwrap();
        assert!(enabled(tmp.path()));
        drop(again);
    }
}
