//! One lazy, persistent MLX process. Cancellation keeps the weights resident.
use serde_json::{json, Value};
use std::{
    io::{BufRead, BufReader, Write},
    path::PathBuf,
    process::{Child, ChildStdin, Command, Stdio},
    sync::{
        atomic::{AtomicBool, AtomicU8, Ordering},
        mpsc, Arc,
    },
    time::{Duration, Instant},
};
use tokio::sync::oneshot;

pub struct Worker {
    tx: mpsc::Sender<Work>,
    busy: Arc<AtomicBool>,
    closing: Arc<AtomicBool>,
    residency: Arc<AtomicU8>,
}
struct Job {
    id: String,
    body: Value,
    cancelled: Arc<AtomicBool>,
    delta: Box<dyn Fn(&str) + Send>,
    progress: Box<dyn Fn(&str) + Send>,
    reply: oneshot::Sender<Result<(), String>>,
}
enum Work {
    Run(Job),
    Release,
    Probe(oneshot::Sender<()>),
    Shutdown,
}
struct Runner {
    child: Child,
    input: ChildStdin,
    replies: mpsc::Receiver<Value>,
}
impl Drop for Runner {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}
impl Runner {
    fn start(mut command: Command) -> Result<Self, String> {
        let mut child = command
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .spawn()
            .map_err(|_| {
                "The local MLX Python environment is missing. Run the local AI setup.".to_string()
            })?;
        let input = child.stdin.take().ok_or("Missing local model input")?;
        let output = child.stdout.take().ok_or("Missing local model output")?;
        let (tx, replies) = mpsc::channel();
        std::thread::spawn(move || {
            for line in BufReader::new(output).lines().map_while(Result::ok) {
                if let Ok(value) = serde_json::from_str(&line) {
                    if tx.send(value).is_err() {
                        break;
                    }
                }
            }
        });
        Ok(Self {
            child,
            input,
            replies,
        })
    }
    fn send(&mut self, value: &Value) -> Result<(), String> {
        writeln!(self.input, "{value}").map_err(|_| "Local model disconnected".into())
    }
    fn run(&mut self, job: &Job, closing: &AtomicBool, residency: &AtomicU8) -> Result<(), String> {
        self.send(&job.body)?;
        let started = Instant::now();
        let mut stopped = None;
        let mut output = 0;
        loop {
            if job.cancelled.load(Ordering::SeqCst) || closing.load(Ordering::SeqCst) {
                if stopped.is_none() {
                    self.send(&json!({"cancel":job.id}))?;
                    stopped = Some(Instant::now());
                }
                if closing.load(Ordering::SeqCst)
                    && stopped.is_some_and(|time| time.elapsed() > Duration::from_secs(2))
                {
                    return Err("Stopped".into());
                }
            }
            if started.elapsed() > Duration::from_secs(180) {
                return Err("Local model timed out. Retry to reload it.".into());
            }
            match self.replies.recv_timeout(Duration::from_millis(20)) {
                Ok(event) if event["id"].as_str() == Some(job.id.as_str()) => {
                    match event["type"].as_str() {
                        Some("status") if stopped.is_none() && event["phase"] == "loading" => {
                            (job.progress)("loading")
                        }
                        Some("ready") => {
                            residency.store(2, Ordering::Release);
                            if stopped.is_none() { (job.progress)("processing"); }
                        }
                        Some("delta") if stopped.is_none() => {
                            if let Some(text) = event["text"].as_str() {
                                output += text.len();
                                (job.delta)(text);
                            }
                        }
                        Some("done") => {
                            return if stopped.is_some() || event["stopped"] == true {
                                Err("Stopped".into())
                            } else if output == 0 {
                                Err("The model returned no text. Please retry.".into())
                            } else {
                                Ok(())
                            }
                        }
                        Some("error") => {
                            return Err(event["error"]
                                .as_str()
                                .unwrap_or("Unsloth inference failed")
                                .into())
                        }
                        _ => {}
                    }
                }
                Ok(_) | Err(mpsc::RecvTimeoutError::Timeout) => {}
                Err(mpsc::RecvTimeoutError::Disconnected) => {
                    return Err("Local model stopped unexpectedly. Please retry.".into())
                }
            }
        }
    }
}
pub fn engine_python() -> PathBuf {
    let home = PathBuf::from(std::env::var_os("HOME").unwrap_or_default());
    let standalone = home.join("Library/Application Support/Whisperpunk/Engine/venv/bin/python");
    std::env::var_os("WHISPERPUNK_ENGINE_PYTHON")
        .or_else(|| std::env::var_os("WHISPERPUNK_UNSLOTH_PYTHON"))
        .map(PathBuf::from)
        .or_else(|| standalone.is_file().then_some(standalone))
        .unwrap_or_else(|| home.join(".unsloth/studio/unsloth_studio/bin/python"))
}
fn command() -> Command {
    let bundled = std::env::current_exe()
        .unwrap_or_default()
        .parent()
        .and_then(|p| p.parent())
        .map(|p| p.join("Resources/setup/unsloth_worker.py"))
        .unwrap_or_default();
    let script = if bundled.exists() {
        bundled
    } else {
        PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../scripts/unsloth_worker.py")
    };
    let mut cmd = Command::new(engine_python());
    cmd.arg("-B").arg(script)
        .env("PYTHONUNBUFFERED", "1")
        .env("HF_HUB_OFFLINE", "1");
    cmd
}
impl Worker {
    pub fn new() -> Self {
        Self::with_command(command)
    }
    fn with_command(factory: impl Fn() -> Command + Send + 'static) -> Self {
        let (tx, rx) = mpsc::channel::<Work>();
        let busy = Arc::new(AtomicBool::new(false));
        let closing = Arc::new(AtomicBool::new(false));
        let residency = Arc::new(AtomicU8::new(0));
        let phase = residency.clone();
        let occupied = busy.clone();
        let shutdown = closing.clone();
        std::thread::spawn(move || {
            let mut runner: Option<Runner> = None;
            while let Ok(work) = rx.recv() {
                if shutdown.load(Ordering::SeqCst) { break; }
                let job = match work {
                    Work::Run(job) => job,
                    Work::Release => {
                        runner = None;
                        phase.store(0, Ordering::Release);
                        continue;
                    }
                    Work::Probe(reply) => {
                        if runner.as_mut().is_some_and(|r| !matches!(r.child.try_wait(), Ok(None))) {
                            runner = None;
                            phase.store(0, Ordering::Release);
                        }
                        let _ = reply.send(());
                        continue;
                    }
                    Work::Shutdown => break,
                };
                let result = (|| {
                    if runner.is_none() {
                        phase.store(1, Ordering::Release);
                        runner = Some(Runner::start(factory())?);
                    }
                    runner.as_mut().unwrap().run(&job, &shutdown, &phase)
                })();
                if result.as_ref().is_err_and(|e| {
                    e.contains("timed out")
                        || e.contains("disconnected")
                        || e.contains("unexpectedly")
                }) {
                    runner = None;
                }
                if runner.is_none() || (result.is_err() && phase.load(Ordering::Acquire)==1) {
                    phase.store(0, Ordering::Release);
                }
                occupied.store(false, Ordering::SeqCst);
                let _ = job.reply.send(result);
            }
        });
        Self { tx, busy, closing, residency }
    }
    pub async fn run(
        &self,
        id: String,
        body: Value,
        cancelled: Arc<AtomicBool>,
        delta: impl Fn(&str) + Send + 'static,
        progress: impl Fn(&str) + Send + 'static,
    ) -> Result<(), String> {
        let waiting = Instant::now();
        let mut announced = false;
        while self
            .busy
            .compare_exchange(false, true, Ordering::SeqCst, Ordering::SeqCst)
            .is_err()
        {
            if self.closing.load(Ordering::SeqCst) || cancelled.load(Ordering::SeqCst) {
                return Err("Stopped".into());
            }
            if !announced {
                progress("waiting");
                announced = true;
            }
            if waiting.elapsed() > Duration::from_secs(180) {
                return Err("Local model did not become ready. Please retry.".into());
            }
            tokio::time::sleep(Duration::from_millis(20)).await;
        }
        if self.closing.load(Ordering::SeqCst) || cancelled.load(Ordering::SeqCst) {
            self.busy.store(false, Ordering::SeqCst);
            return Err("Stopped".into());
        }
        let (reply, rx) = oneshot::channel();
        if self
            .tx
            .send(Work::Run(Job {
                id,
                body,
                cancelled,
                delta: Box::new(delta),
                progress: Box::new(progress),
                reply,
            }))
            .is_err()
        {
            self.busy.store(false, Ordering::SeqCst);
            return Err("Local model worker unavailable".into());
        }
        rx.await
            .map_err(|_| "Local model worker stopped".to_string())?
    }
    pub async fn residency(&self) -> &'static str {
        // A sleeping warm process is checked only when the user asks for its status.
        if !self.busy.load(Ordering::Acquire) && !self.closing.load(Ordering::Acquire) {
            let (reply, answer) = oneshot::channel();
            if self.tx.send(Work::Probe(reply)).is_ok() {
                let _ = tokio::time::timeout(Duration::from_millis(200), answer).await;
            }
        }
        match self.residency.load(Ordering::Acquire) {
            1 => "loading",
            2 => "resident",
            _ => "cold",
        }
    }
    pub fn shutdown(&self) {
        if !self.closing.swap(true, Ordering::SeqCst) {
            let _ = self.tx.send(Work::Shutdown);
        }
    }
    pub fn release(&self) {
        let _ = self.tx.send(Work::Release);
    }
}
impl Drop for Worker {
    fn drop(&mut self) {
        self.shutdown();
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[tokio::test]
    async fn model_status_and_explicit_unload_follow_the_owned_child() {
        let dir=tempfile::tempdir().unwrap();
        let loads=dir.path().join("loads");
        let log=loads.clone();
        let worker=Worker::with_command(move ||{
            let mut cmd=Command::new("python3");
            cmd.args(["-u","-c",r#"import json,sys
with open(sys.argv[1],"a") as file:file.write("load\n")
for line in sys.stdin:
 job=json.loads(line)
 for kind in ("ready","delta","done"):print(json.dumps({"id":job["id"],"type":kind,"text":"ok"}),flush=True)
"#]).arg(&log);
            cmd
        });
        assert_eq!(worker.residency().await,"cold");
        for id in ["one","two"] {
            worker.run(id.into(),json!({"id":id}),Arc::new(AtomicBool::new(false)),|_|{},|_|{}).await.unwrap();
            assert_eq!(worker.residency().await,"resident");
            worker.release();
            assert_eq!(worker.residency().await,"cold");
        }
        assert_eq!(std::fs::read_to_string(loads).unwrap(),"load\nload\n");
    }
    #[tokio::test]
    async fn latest_request_waits_for_cold_cancellation_without_replaying_superseded_requests() {
        let directory = tempfile::tempdir().unwrap();
        let count = directory.path().join("jobs");
        let gate = directory.path().join("release");
        let log = count.clone();
        let release = gate.clone();
        let worker = Arc::new(Worker::with_command(move || {
            let mut cmd = Command::new("python3");
            cmd.args([
                "-u",
                "-c",
                r#"import sys,json,time
from pathlib import Path
with open(sys.argv[1],'a') as f:f.write('load\n')
for line in sys.stdin:
 r=json.loads(line)
 if 'cancel' in r:
  while not Path(sys.argv[2]).exists():time.sleep(.005)
  print(json.dumps({'id':r['cancel'],'type':'done','stopped':True}),flush=True)
 else:
  with open(sys.argv[1],'a') as f:f.write(r['id']+'\n')
  print(json.dumps({'id':r['id'],'type':'delta','text':'READY'}),flush=True)
  if r['id']!='first':print(json.dumps({'id':r['id'],'type':'done'}),flush=True)
"#,
            ])
            .arg(&log)
            .arg(&release);
            cmd
        }));
        let started = Arc::new(tokio::sync::Notify::new());
        let first_cancel = Arc::new(AtomicBool::new(false));
        let run = worker.clone();
        let signal = started.clone();
        let cancelled = first_cancel.clone();
        let first = tokio::spawn(async move {
            run.run(
                "first".into(),
                json!({"id":"first"}),
                cancelled,
                move |_| signal.notify_one(),
                |_| {},
            )
            .await
        });
        tokio::time::timeout(Duration::from_secs(5), started.notified())
            .await
            .unwrap();
        first_cancel.store(true, Ordering::SeqCst);
        first.abort();
        let _ = first.await;
        let waiting = Arc::new(tokio::sync::Notify::new());
        let run = worker.clone();
        let signal = waiting.clone();
        let middle = tokio::spawn(async move {
            run.run(
                "superseded".into(),
                json!({"id":"superseded"}),
                Arc::new(AtomicBool::new(false)),
                |_| {},
                move |phase| {
                    if phase == "waiting" {
                        signal.notify_one()
                    }
                },
            )
            .await
        });
        tokio::time::timeout(Duration::from_secs(5), waiting.notified())
            .await
            .unwrap();
        middle.abort();
        let _ = middle.await;
        let waiting = Arc::new(tokio::sync::Notify::new());
        let run = worker.clone();
        let signal = waiting.clone();
        let latest = tokio::spawn(async move {
            run.run(
                "latest".into(),
                json!({"id":"latest"}),
                Arc::new(AtomicBool::new(false)),
                |_| {},
                move |phase| {
                    if phase == "waiting" {
                        signal.notify_one()
                    }
                },
            )
            .await
        });
        tokio::time::timeout(Duration::from_secs(5), waiting.notified())
            .await
            .unwrap();
        std::fs::write(gate, "ready").unwrap();
        tokio::time::timeout(Duration::from_secs(5), latest)
            .await
            .unwrap()
            .unwrap()
            .unwrap();
        assert_eq!(
            std::fs::read_to_string(count).unwrap(),
            "load\nfirst\nlatest\n"
        );
    }
    #[tokio::test]
    async fn repeated_requests_reuse_one_process_and_do_not_unload_after_a_reply() {
        let count = tempfile::NamedTempFile::new().unwrap();
        let path = count.path().to_owned();
        let worker = Worker::with_command(move || {
            let mut cmd = Command::new("python3");
            cmd.args([
                "-u",
                "-c",
                r#"import sys,json
with open(sys.argv[1],'a') as f:f.write('load\n')
for line in sys.stdin:
 r=json.loads(line)
 if 'cancel' not in r:
  print(json.dumps({'id':r['id'],'type':'delta','text':'READY'}),flush=True)
  print(json.dumps({'id':r['id'],'type':'done'}),flush=True)
"#,
            ])
            .arg(&path);
            cmd
        });
        for id in ["first", "second", "third"] {
            let text = Arc::new(std::sync::Mutex::new(String::new()));
            let output = text.clone();
            worker
                .run(
                    id.into(),
                    json!({"id":id}),
                    Arc::new(AtomicBool::new(false)),
                    move |part| output.lock().unwrap().push_str(part),
                    |_| {},
                )
                .await
                .unwrap();
            assert_eq!(*text.lock().unwrap(), "READY");
        }
        assert_eq!(std::fs::read_to_string(count.path()).unwrap(), "load\n");
    }

    #[tokio::test]
    async fn stopping_drains_the_old_reply_and_keeps_the_model_for_the_next_question() {
        let count = tempfile::NamedTempFile::new().unwrap();
        let path = count.path().to_owned();
        let worker = Worker::with_command(move || {
            let mut cmd = Command::new("python3");
            cmd.args(["-u", "-c", r#"import sys,json
with open(sys.argv[1],'a') as f:f.write('load\n')
for line in sys.stdin:
 r=json.loads(line)
 if 'cancel' in r:
  print(json.dumps({'id':r['cancel'],'type':'delta','text':'STALE'}),flush=True)
  print(json.dumps({'id':r['cancel'],'type':'done','stopped':True}),flush=True)
 else:
  print(json.dumps({'id':r['id'],'type':'delta','text':'BEGIN' if r['id']=='first' else 'NEXT'}),flush=True)
  if r['id']!='first':print(json.dumps({'id':r['id'],'type':'done'}),flush=True)
"#]).arg(&path);
            cmd
        });
        let cancelled = Arc::new(AtomicBool::new(false));
        let stop = cancelled.clone();
        let result = worker
            .run(
                "first".into(),
                json!({"id":"first"}),
                cancelled,
                move |part| {
                    assert_eq!(
                        part, "BEGIN",
                        "a cancelled reply must not deliver stale text"
                    );
                    stop.store(true, Ordering::SeqCst);
                },
                |_| {},
            )
            .await;
        assert_eq!(result, Err("Stopped".into()));
        let output = Arc::new(std::sync::Mutex::new(String::new()));
        let text = output.clone();
        worker
            .run(
                "next".into(),
                json!({"id":"next"}),
                Arc::new(AtomicBool::new(false)),
                move |part| text.lock().unwrap().push_str(part),
                |_| {},
            )
            .await
            .unwrap();
        assert_eq!(*output.lock().unwrap(), "NEXT");
        assert_eq!(std::fs::read_to_string(count.path()).unwrap(), "load\n");
    }
}
