use serde_json::{json, Value};
use std::{
    io::{BufRead, BufReader, Write},
    path::PathBuf,
    process::{Child, ChildStdin, Command, Stdio},
    sync::{
        atomic::{AtomicU64, AtomicU8, Ordering},
        mpsc, Arc,
    },
    time::{Duration, Instant},
};

pub fn helper() -> PathBuf {
    #[cfg(target_os = "macos")]
    {
        let bundled = std::env::current_exe()
            .unwrap_or_default()
            .with_file_name("whisperpunk-asr");
        if bundled.exists() {
            bundled
        } else {
            PathBuf::from(env!("CARGO_MANIFEST_DIR"))
                .join("../native/.build/release/WhisperpunkASR")
        }
    }
    #[cfg(not(target_os = "macos"))]
    {
        std::env::current_exe().unwrap_or_default()
    }
}

pub(crate) fn setup_script(name: &str) -> PathBuf {
    let installed = std::env::current_exe().ok().and_then(|exe| {
        Some(exe.parent()?.parent()?.join("Resources/setup").join(name))
    });
    installed.filter(|p| p.is_file()).unwrap_or_else(||
        PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../scripts").join(name))
}
#[cfg(target_os = "macos")]
pub(crate) fn mlx_process(script: &str, mode: &str) -> Result<Process, String> {
    let python = std::path::PathBuf::from(std::env::var_os("HOME").unwrap_or_default())
        .join(".unsloth/studio/unsloth_studio/bin/python");
    let mut cmd = Command::new(python);
    cmd.arg("-IB")
        .arg(crate::engine::setup_script(script))
        .arg(mode);
    Process::start_command(cmd)
        .map_err(|_| "This action requires the local Studio MLX environment.".into())
}

pub(crate) fn studio_process(mode: &str) -> Result<Process, String> {
    studio_worker(mode, None)
}

fn studio_worker(mode: &str, config: Option<PathBuf>) -> Result<Process, String> {
    let mut cmd = Command::new(if cfg!(target_os="macos") {"/usr/bin/python3"} else {"python3"});
    cmd.args(["-IB"]).arg(setup_script("studio_api.py")).arg(mode).args(config);
    Process::start_command(cmd)
}

pub(crate) struct Process {
    child: Child,
    input: ChildStdin,
    replies: mpsc::Receiver<Value>,
}
impl Drop for Process {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}
pub const REQUEST_TIMEOUT: &str = "Model timed out. Hold your shortcut to try again.";

impl Process {
    fn start(model: &str) -> Result<Self, String> {
        match model {
            "nemotron" => {
                // The original Metal runner exposes acoustic language tags and
                // token confidence. Studio's text endpoint omits both.
                #[cfg(target_os = "macos")]
                if let Some(dir) = std::env::var_os("WHISPERPUNK_MODELS") {
                    let config = PathBuf::from(&dir).with_file_name("speech-server.json");
                    if config.is_file() {
                        return studio_worker("speech", Some(config));
                    }
                    let weights = PathBuf::from(dir).join("nemotron-3.5-asr-streaming-0.6b-Q8_0.gguf");
                    let runner = std::env::current_exe().map_err(|e| e.to_string())?
                        .with_file_name("whisperpunk-nemotron");
                    if weights.is_file() && runner.is_file() {
                        let mut command = Command::new(runner);
                        command.arg(weights);
                        return Self::start_command(command);
                    }
                }
                studio_process("speech")
            }
            _ => Err("Select Nemotron in Unsloth Studio.".into()),
        }
    }

    pub(crate) fn start_command(mut cmd: Command) -> Result<Self, String> {
        let mut child = cmd
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::inherit())
            .spawn()
            .map_err(|e| format!("Could not start model runner: {e}"))?;
        let input = child.stdin.take().ok_or("Missing engine input")?;
        let output = child.stdout.take().ok_or("Missing engine output")?;
        let (tx, replies) = mpsc::channel();
        std::thread::spawn(move || {
            for line in BufReader::new(output).lines().map_while(Result::ok) {
                if let Ok(value) = serde_json::from_str::<Value>(&line) {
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

    pub(crate) fn exited(&mut self) -> bool {
        !matches!(self.child.try_wait(), Ok(None))
    }

    pub(crate) fn request(
        &mut self,
        request: Value,
        generation: u64,
        active: &AtomicU64,
        timeout: Duration,
    ) -> Result<Value, String> {
        self.request_inner(request, generation, active, timeout, false, None)
    }

    // Once a paste is posted it cannot be undone. Give the native helper time
    // to restore its pasteboard instead of killing it in the middle of defer.
    pub(crate) fn request_delivery(
        &mut self,
        request: Value,
        generation: u64,
        active: &AtomicU64,
        timeout: Duration,
    ) -> Result<Value, String> {
        self.request_inner(request, generation, active, timeout, true, None)
    }

    pub(crate) fn stream_plan(
        &mut self, request: Value, generation: u64, active: &AtomicU64,
        hard_stop: Instant, callback: &mut dyn FnMut(Value) -> Result<Value,String>,
    ) -> Result<Value,String> {
        self.request_inner(request, generation, active, Duration::from_secs(85), false, Some((hard_stop,callback)))
    }

    pub(crate) fn live_steps(
        &mut self, request: Value, generation: u64, active: &AtomicU64,
        hard_stop: Instant, callback: &mut dyn FnMut(Value) -> Result<Value,String>,
    ) -> Result<Value,String> {
        self.request_inner(request, generation, active, Duration::from_secs(30), false, Some((hard_stop,callback)))
    }

    fn request_inner(
        &mut self,
        request: Value,
        generation: u64,
        active: &AtomicU64,
        timeout: Duration,
        finish_on_cancel: bool,
        mut callback: Option<(Instant, &mut dyn FnMut(Value) -> Result<Value,String>)>,
    ) -> Result<Value, String> {
        if active.load(Ordering::SeqCst) != generation { return Err("Cancelled".into()); }
        writeln!(self.input, "{request}").map_err(|e| e.to_string())?;
        let hard_stop=callback.as_ref().map(|(end,_)| *end);
        let mut deadline = Instant::now() + timeout;
        let mut cancelled = false;
        loop {
            if active.load(Ordering::SeqCst) != generation {
                if !finish_on_cancel {
                    return Err("Cancelled".into());
                }
                if !cancelled {
                    let _ = writeln!(self.input, "cancel");
                    cancelled = true;
                }
            }
            if Instant::now() > deadline || hard_stop.is_some_and(|end| Instant::now()>=end) {
                return Err(REQUEST_TIMEOUT.into());
            }
            match self.replies.recv_timeout(Duration::from_millis(50)) {
                Ok(value) if value.get("error").is_some_and(|e| !e.is_null()) => {
                    return Err(value["error"].as_str().unwrap_or("Engine failed").into())
                }
                Ok(mut value) if value.get("checkpoint").is_some() && callback.is_some() => {
                    let paused = Instant::now();
                    let (end,handler)=callback.as_mut().unwrap();
                    let reply = handler(value["checkpoint"].take())?;
                    if Instant::now()>=*end {return Err(REQUEST_TIMEOUT.into());}
                    if active.load(Ordering::SeqCst) != generation { return Err("Cancelled".into()); }
                    writeln!(self.input, "{reply}").map_err(|e| e.to_string())?;
                    deadline += paused.elapsed();
                }
                Ok(value) => return Ok(value),
                Err(mpsc::RecvTimeoutError::Timeout) => (),
                Err(_) => return Err("Model process stopped unexpectedly. Try again.".into()),
            }
        }
    }
}

/// Drop and reap idle model processes while keeping the job channel alive.
pub(crate) fn receive_job<T>(
    rx: &mpsc::Receiver<T>,
    engines: &mut [&mut Option<Process>],
    idle: Duration,
    residency: Option<&AtomicU8>,
) -> Option<T> {
    loop {
        match rx.recv_timeout(idle) {
            Ok(job) => return Some(job),
            Err(mpsc::RecvTimeoutError::Timeout) => {
                for engine in engines.iter_mut() {
                    **engine = None;
                }
                if let Some(state) = residency {
                    state.store(0, Ordering::SeqCst);
                }
            }
            Err(mpsc::RecvTimeoutError::Disconnected) => return None,
        }
    }
}

pub struct Job {
    pub generation: u64,
    pub model: String,
    pub language: String,
    pub audio: Option<Vec<f32>>,
    pub in_memory: bool,
    pub final_result: bool,
}
fn select_speech_job(jobs: Vec<Job>, generation: u64) -> Option<Job> {
    jobs.into_iter()
        .filter(|job| job.generation == generation)
        .max_by_key(|job| (job.final_result, job.audio.is_some()))
}

pub struct Reply {
    pub generation: u64,
    pub final_result: bool,
    pub preparation: bool,
    pub result: Result<String, String>,
    pub elapsed: Duration,
    pub audio_samples: usize,
    pub fed_samples: usize,
    pub incremental: bool,
    pub decode_passes: u64,
}

struct SpeechStream {
    generation: u64,
    language: String,
    samples: usize,
}

pub fn start(active: Arc<AtomicU64>) -> (mpsc::Sender<Job>, mpsc::Receiver<Reply>) {
    start_with_state(active, Arc::new(AtomicU8::new(0)))
}
pub fn start_with_state(
    active: Arc<AtomicU64>,
    residency: Arc<AtomicU8>,
) -> (mpsc::Sender<Job>, mpsc::Receiver<Reply>) {
    start_with_factory(active, residency, Process::start)
}

fn start_with_factory(
    active: Arc<AtomicU64>,
    residency: Arc<AtomicU8>,
    mut spawn: impl FnMut(&str) -> Result<Process, String> + Send + 'static,
) -> (mpsc::Sender<Job>, mpsc::Receiver<Reply>) {
    let (tx, rx) = mpsc::channel::<Job>();
    let (out, results) = mpsc::channel();
    std::thread::spawn(move || {
        let mut process: Option<Process> = None;
        let mut loaded = String::new();
        let mut streaming = false;
        let mut stream: Option<SpeechStream> = None;
        while let Some(job) = receive_job(
            &rx,
            &mut [&mut process],
            Duration::from_secs(600),
            Some(&residency),
        ) {
            // Coalesce pending work after a cold load. A final take wins over
            // queued previews; newer generations still cancel older work.
            let mut queued = vec![job];
            queued.extend(rx.try_iter());
            let Some(job) = select_speech_job(queued, active.load(Ordering::SeqCst)) else {
                continue;
            };
            if job.generation != active.load(Ordering::SeqCst) {
                continue;
            }
            let preparation = job.audio.is_none();
            let started = Instant::now();
            let (mut audio_samples, mut fed_samples, mut incremental, mut decode_passes) =
                (0, 0, false, 0);
            let result = (|| {
                if loaded != job.model {
                    process = None;
                }
                let cold = process.is_none();
                if cold {
                    streaming = false;
                    stream = None;
                    residency.store(1, Ordering::SeqCst);
                    process = Some(spawn(&job.model)?);
                    loaded = job.model.clone();
                }
                let mut wav = None;
                let mut pcm16 = None;
                let mut op = None;
                if let Some(samples) = job.audio {
                    if job.in_memory {
                        let ready = process.as_mut().ok_or("Speech unavailable")?.request(
                            json!({"op":"reset"}), job.generation, &active,
                            // First Metal initialization can outlast the warm reset timeout.
                            Duration::from_secs(if cold { 30 } else { 5 }),
                        )?;
                        if ready["pcm16"] != true {
                            return Err("Live requires the local Nemotron runner".into());
                        }
                        stream = None;
                        streaming = ready["streaming"] == true;
                    }
                    audio_samples = samples.len();
                    let samples = if streaming && job.model == "nemotron" {
                        incremental = true;
                        // The resampler pads its last FFT block. Retain a short
                        // tail until the next snapshot supplies real lookahead.
                        let end = if job.final_result {
                            samples.len()
                        } else {
                            samples
                                .len()
                                .saturating_sub(crate::audio::RESAMPLE_TAIL_SAMPLES)
                        };
                        if stream.as_ref().is_none_or(|s| {
                            s.generation != job.generation
                                || s.language != job.language
                                || s.samples > end
                        }) {
                            let engine = process.as_mut().ok_or("Engine unavailable")?;
                            if !job.in_memory {
                                engine.request(
                                    json!({"op":"reset"}),
                                    job.generation,
                                    &active,
                                    Duration::from_secs(60),
                                )?;
                            }
                            engine.request(
                                json!({"op":"begin","language":job.language}),
                                job.generation,
                                &active,
                                Duration::from_secs(60),
                            )?;
                            stream = Some(SpeechStream {
                                generation: job.generation,
                                language: job.language.clone(),
                                samples: 0,
                            });
                        }
                        let cursor = stream.as_mut().ok_or("Speech stream unavailable")?;
                        let start = cursor.samples;
                        cursor.samples = end;
                        op = Some(if job.final_result { "finish" } else { "feed" });
                        &samples[start..end]
                    } else {
                        // Cactus and non-streaming runners retain their rolling
                        // preview; final recognition still receives the full take.
                        &samples[if job.final_result {
                            0
                        } else {
                            samples.len().saturating_sub(16_000 * 20)
                        }..]
                    };
                    fed_samples = samples.len();
                    if job.in_memory {
                        use base64::{engine::general_purpose::STANDARD, Engine};
                        let bytes = samples.iter().flat_map(|v|
                            ((v.clamp(-1.0, 1.0) * i16::MAX as f32) as i16).to_le_bytes()
                        ).collect::<Vec<_>>();
                        pcm16 = Some(STANDARD.encode(bytes));
                    } else {
                        let file = tempfile::Builder::new()
                            .suffix(".wav")
                            .tempfile()
                            .map_err(|e| e.to_string())?;
                        let mut writer = hound::WavWriter::create(
                            file.path(),
                            hound::WavSpec {
                                channels: 1,
                                sample_rate: 16000,
                                bits_per_sample: 16,
                                sample_format: hound::SampleFormat::Int,
                            },
                        )
                        .map_err(|e| e.to_string())?;
                        for sample in samples {
                            writer
                                .write_sample((sample.clamp(-1.0, 1.0) * i16::MAX as f32) as i16)
                                .map_err(|e| e.to_string())?;
                        }
                        writer.finalize().map_err(|e| e.to_string())?;
                        wav = Some(file);
                    }
                }
                // A readiness request has no user output. Let a cold load
                // finish across quick taps/cancellation instead of repeatedly
                // killing and reloading the same weights. ASR stays cancellable.
                let warming = AtomicU64::new(job.generation);
                let mut request = json!({"op":op,"model":job.model,"language":job.language,"path":wav.as_ref().map(|f| f.path())});
                if let Some(encoded) = pcm16 { request["pcm16"] = Value::String(encoded); }
                let value = process.as_mut().ok_or("Engine unavailable")?.request(
                    request,
                    job.generation,
                    if preparation { &warming } else { &active },
                    Duration::from_secs(60),
                )?;
                if preparation {
                    streaming = value["streaming"].as_bool().unwrap_or(false);
                }
                if job.final_result {
                    stream = None;
                }
                decode_passes = value["decode_passes"].as_u64().unwrap_or(0);
                Ok(value["text"].as_str().unwrap_or("").trim().to_string())
            })();
            if result.is_err() {
                process = None;
                residency.store(0, Ordering::SeqCst);
            } else {
                residency.store(2, Ordering::SeqCst);
            }
            if out
                .send(Reply {
                    generation: job.generation,
                    final_result: job.final_result,
                    preparation,
                    result,
                    elapsed: started.elapsed(),
                    audio_samples,
                    fed_samples,
                    incremental,
                    decode_passes,
                })
                .is_err()
            {
                break;
            }
        }
        residency.store(0, Ordering::SeqCst);
    });
    (tx, results)
}

#[cfg(not(target_os = "macos"))]
pub fn paste(text: &str) -> Result<(), String> {
    #[cfg(not(target_os = "macos"))]
    {
        use enigo::{
            Direction::{Click, Press, Release},
            Enigo, Key, Keyboard, Settings,
        };
        let mut clipboard = arboard::Clipboard::new().map_err(|e| e.to_string())?;
        clipboard.set_text(text).map_err(|e| e.to_string())?;
        let mut keyboard = Enigo::new(&Settings::default()).map_err(|e| e.to_string())?;
        keyboard
            .key(Key::Control, Press)
            .map_err(|e| e.to_string())?;
        let result = keyboard
            .key(Key::Unicode('v'), Click)
            .map_err(|e| e.to_string());
        let release = keyboard
            .key(Key::Control, Release)
            .map_err(|e| e.to_string());
        result?;
        release?;
    }
    Ok(())
}

#[cfg(all(test, unix))]
mod tests {
    use super::*;
    fn fake(script: &str) -> Process {
        let mut command = Command::new("/bin/sh");
        command.args(["-c", script]);
        Process::start_command(command).unwrap()
    }
    #[test]
    fn streaming_feeds_each_sample_once_and_finalizes_only_the_tail() {
        let active = Arc::new(AtomicU64::new(1));
        let mut spawns = 0;
        let (jobs, replies) =
            start_with_factory(active.clone(), Arc::new(AtomicU8::new(0)), move |_| {
                spawns += 1;
                assert_eq!(spawns, 1);
                let mut command = Command::new("python3");
                command.args([
                    "-u",
                    "-c",
                    r#"
import json,struct,sys,wave
audio=[]; active=False
for line in sys.stdin:
 r=json.loads(line); op=r.get('op'); reply={'ready':True,'streaming':True}
 if op=='reset': audio=[]; active=False
 elif op=='begin':
  assert not active
  active=True
 elif op in ['feed','finish']:
  assert active
  with wave.open(r['path'],'rb') as wav:
   assert (wav.getframerate(),wav.getnchannels())==(16000,1)
   n=wav.getnframes(); audio+=list(struct.unpack('<%dh'%n,wav.readframes(n)))
  reply={'text':'live draft','streaming':True}
  if op=='finish':
   assert audio in [[-16383]*16000+[8191]*16000+[24575]*16000,[16383]*16000]
   reply={'text':'first middle final' if len(audio)==48000 else 'new take','decode_passes':1}
   active=False
 else: assert op is None and r['path'] is None
 print(json.dumps(reply),flush=True)
"#,
                ]);
                Process::start_command(command)
            });
        let send = |id, audio, final_result| {
            jobs.send(Job {
                in_memory: false,
                generation: id,
                model: "nemotron".into(),
                language: "en_ru".into(),
                audio,
                final_result,
            })
            .unwrap();
            replies.recv_timeout(Duration::from_secs(2)).unwrap()
        };
        assert!(send(1, None, false).result.is_ok());
        assert_eq!(send(1, Some(vec![-0.5; 16000]), false).fed_samples, 12800);
        let mut all = vec![-0.5; 16000];
        all.extend(vec![0.25; 16000]);
        all.extend(vec![0.75; 16000]);
        assert_eq!(
            send(1, Some(all[..40000].to_vec()), false).fed_samples,
            24000
        );
        let final_reply = send(1, Some(all), true);
        assert!(final_reply.incremental && final_reply.final_result);
        assert_eq!(
            (final_reply.audio_samples, final_reply.fed_samples),
            (48000, 11200)
        );
        assert_eq!(final_reply.result.unwrap(), "first middle final");
        // Abandon an active partial take. A new generation must reset its
        // decoder and PCM cursor, while retaining the loaded model process.
        active.store(2, Ordering::SeqCst);
        assert!(send(2, Some(vec![0.9; 16000]), false).result.is_ok());
        active.store(3, Ordering::SeqCst);
        assert!(send(3, None, false).result.is_ok());
        let next = send(3, Some(vec![0.5; 16000]), true);
        assert_eq!(next.fed_samples, 16000);
        assert_eq!(next.result.unwrap(), "new take");
    }
    #[test]
    fn nonstreaming_models_keep_rolling_previews_and_the_complete_final_take() {
        let (jobs, replies) = start_with_factory(
            Arc::new(AtomicU64::new(1)),
            Arc::new(AtomicU8::new(0)),
            |_| {
                let mut command = Command::new("python3");
                command.args([
                    "-u",
                    "-c",
                    r#"
import json,struct,sys,wave
for expected in [None,320000,336000]:
 r=json.loads(sys.stdin.readline()); assert r.get('op') is None
 if expected is not None:
  with wave.open(r['path'],'rb') as wav:
   assert wav.getnframes()==expected
   assert struct.unpack('<h',wav.readframes(1))[0]==(16383 if expected==320000 else -16383)
 print('{"text":"complete"}',flush=True)
"#,
                ]);
                Process::start_command(command)
            },
        );
        let send = |audio, final_result| {
            jobs.send(Job {
                in_memory: false,
                generation: 1,
                model: "cactus".into(),
                language: "en".into(),
                audio,
                final_result,
            })
            .unwrap();
            replies.recv_timeout(Duration::from_secs(2)).unwrap()
        };
        assert!(send(None, false).result.is_ok());
        let mut audio = vec![-0.5; 16000];
        audio.extend(vec![0.5; 320000]);
        let draft = send(Some(audio.clone()), false);
        assert!(!draft.incremental);
        assert_eq!(draft.fed_samples, 320000);
        let final_reply = send(Some(audio), true);
        assert_eq!(final_reply.fed_samples, 336000);
        assert_eq!(final_reply.result.unwrap(), "complete");
    }
    #[test]
    fn released_audio_waits_for_a_cold_model_without_reloading_or_losing_samples() {
        let active = Arc::new(AtomicU64::new(1));
        let residency = Arc::new(AtomicU8::new(0));
        let (loading, load_started) = mpsc::channel();
        let mut spawns = 0;
        let (jobs, replies) = start_with_factory(active, residency, move |_| {
            spawns += 1;
            assert_eq!(spawns, 1, "the queued take reloaded the warming model");
            loading.send(()).unwrap();
            let script = r#"
import json, struct, sys, time, wave
json.loads(sys.stdin.readline())
time.sleep(.15)
print(json.dumps({"text":""}), flush=True)
take = json.loads(sys.stdin.readline())
with wave.open(take["path"], "rb") as audio:
    assert (audio.getnframes(), audio.getframerate(), audio.getnchannels()) == (8000,16000,1)
    assert struct.unpack("<h", audio.readframes(1))[0] == 8191
print(json.dumps({"text":"hello"}), flush=True)
"#;
            let mut command = Command::new("python3");
            command.args(["-u", "-c", script]);
            Process::start_command(command)
        });
        jobs.send(Job {
            in_memory: false,
            generation: 1,
            model: "nemotron".into(),
            language: "en_ru".into(),
            audio: None,
            final_result: false,
        })
        .unwrap();
        load_started.recv_timeout(Duration::from_secs(1)).unwrap();
        // The early draft queued during loading must not delay the final take.
        jobs.send(Job {
            in_memory: false,
            generation: 1,
            model: "nemotron".into(),
            language: "en_ru".into(),
            audio: Some(vec![0.1; 4000]),
            final_result: false,
        })
        .unwrap();
        // Capture has already stopped; its samples belong to the pending final job.
        jobs.send(Job {
            in_memory: false,
            generation: 1,
            model: "nemotron".into(),
            language: "en_ru".into(),
            audio: Some(vec![0.25; 8000]),
            final_result: true,
        })
        .unwrap();
        let warm = replies.recv_timeout(Duration::from_secs(2)).unwrap();
        assert!(warm.preparation && warm.result.is_ok());
        let final_reply = replies.recv_timeout(Duration::from_secs(2)).unwrap();
        assert!(!final_reply.preparation && final_reply.final_result);
        assert_eq!(final_reply.result.unwrap(), "hello");
    }
    #[test]
    fn newest_generation_wins_even_over_an_older_final_take() {
        let job = |generation, final_result, sample| Job {
            in_memory: false,
            generation,
            final_result,
            model: "nemotron".into(),
            language: "en_ru".into(),
            audio: Some(vec![sample]),
        };
        let selected = select_speech_job(
            vec![job(1, true, 1.0), job(2, false, 2.0), job(2, false, 3.0)],
            2,
        )
        .unwrap();
        assert_eq!(selected.audio.unwrap(), [3.0]);
        assert!(select_speech_job(vec![job(1, true, 1.0)], 3).is_none());
    }
    #[test]
    fn idle_worker_reaps_model_and_accepts_next_request() {
        let (tx, rx) = mpsc::channel();
        let mut process = Some(fake("read line"));
        let pid = process.as_ref().unwrap().child.id();
        let worker = std::thread::spawn(move || {
            let residency = AtomicU8::new(2);
            let job = receive_job(
                &rx,
                &mut [&mut process],
                Duration::from_millis(30),
                Some(&residency),
            );
            assert!(process.is_none());
            assert_eq!(residency.load(Ordering::SeqCst), 0);
            let mut reloaded = fake("while read line; do echo '{\"text\":\"awake\"}'; done");
            assert_eq!(
                reloaded
                    .request(json!({}), 0, &AtomicU64::new(0), Duration::from_secs(1))
                    .unwrap()["text"],
                "awake"
            );
            job
        });
        std::thread::sleep(Duration::from_millis(150));
        assert!(!Command::new("kill")
            .args(["-0", &pid.to_string()])
            .stderr(Stdio::null())
            .status()
            .unwrap()
            .success());
        tx.send(42).unwrap();
        assert_eq!(worker.join().unwrap(), Some(42));
    }
    #[test]
    fn empty_transcripts_do_not_block_the_next_request() {
        let active = AtomicU64::new(1);
        let mut process = fake("while read line; do echo '{\"text\":\"\"}'; done");
        for _ in 0..3 {
            let value = process
                .request(json!({}), 1, &active, Duration::from_secs(2))
                .unwrap();
            assert_eq!(value["text"], "");
        }
    }
    #[test]
    fn hung_inference_can_be_cancelled_and_replaced() {
        let active = Arc::new(AtomicU64::new(1));
        let cancel = active.clone();
        let canceller = std::thread::spawn(move || {
            std::thread::sleep(Duration::from_millis(75));
            cancel.store(2, Ordering::SeqCst);
        });
        let mut process = fake("read line; read another_line");
        assert_eq!(
            process
                .request(json!({}), 1, &active, Duration::from_secs(1))
                .unwrap_err(),
            "Cancelled"
        );
        drop(process); // Kills and reaps the blocked native process.
        canceller.join().unwrap();
        let mut fresh = fake("while read line; do echo '{\"text\":\"recovered\"}'; done");
        assert_eq!(
            fresh
                .request(json!({}), 2, &active, Duration::from_secs(2))
                .unwrap()["text"],
            "recovered"
        );
    }
    #[test]
    fn hung_inference_has_a_deadline() {
        let mut process = fake("read line; read another_line");
        let started = Instant::now();
        assert!(process
            .request(json!({}), 0, &AtomicU64::new(0), Duration::from_millis(100))
            .unwrap_err()
            .contains("timed out"));
        assert!(started.elapsed() < Duration::from_secs(1));
    }
    #[test]
    fn cancelled_delivery_can_finish_native_cleanup() {
        let active = Arc::new(AtomicU64::new(1));
        let cancel = active.clone();
        let canceller = std::thread::spawn(move || {
            std::thread::sleep(Duration::from_millis(50));
            cancel.store(2, Ordering::SeqCst);
        });
        let mut process = fake("read request; read cancellation; test \"$cancellation\" = cancel && echo '{\"message\":\"restored\"}'");
        let result = process
            .request_delivery(json!({}), 1, &active, Duration::from_secs(2))
            .unwrap();
        assert_eq!(result["message"], "restored");
        canceller.join().unwrap();
    }
}
