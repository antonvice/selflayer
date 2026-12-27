//! Speak action receipts and answers off the shortcut controller.
use crate::engine::{self, Process};
use base64::{engine::general_purpose::STANDARD, Engine};
use std::{
    io::Write,
    process::{Command, Stdio},
    sync::{
        atomic::{AtomicU64, Ordering},
        mpsc, Arc,
    },
    time::{Duration, Instant},
};

pub struct Job {
    pub generation: u64,
    pub text: String,
    pub ambient: bool,
}

pub struct Reply {
    pub generation: u64,
    pub result: Result<&'static str, String>,
}

pub fn start(active: Arc<AtomicU64>) -> (mpsc::Sender<Job>, mpsc::Receiver<Reply>) {
    let (tx, rx) = mpsc::channel::<Job>();
    let (out, replies) = mpsc::channel();
    std::thread::spawn(move || {
        let mut studio = None;
        while let Some(job) =
            engine::receive_job(&rx, &mut [&mut studio], Duration::from_secs(600), None)
        {
            if active.load(Ordering::SeqCst) != job.generation {
                continue;
            }
            let result = speak(&job, &active, &mut studio);
            if out.send(Reply { generation: job.generation, result }).is_err() {
                break;
            }
        }
    });
    (tx, replies)
}

fn speak(job: &Job, active: &AtomicU64, studio: &mut Option<Process>) -> Result<&'static str, String> {
    let text: String = job.text.chars().take(300).collect();
    let cyrillic = text.chars().any(|c| ('\u{0400}'..='\u{04ff}').contains(&c));
    let mut wave = None;
    if !cyrillic {
        if studio.is_none() {
            *studio = engine::studio_process("speak").ok();
        }
        if let Some(process) = studio.as_mut() {
            match process.request(
                serde_json::json!({"text":text}),
                job.generation,
                active,
                Duration::from_secs(5),
            ) {
                Ok(value) => wave = value["wav"].as_str().and_then(|wav| STANDARD.decode(wav).ok()),
                Err(_) => *studio = None,
            }
        }
    }
    if active.load(Ordering::SeqCst) != job.generation {
        return Err("Cancelled".into());
    }
    let mut file = tempfile::Builder::new()
        .suffix(if wave.is_some() { ".wav" } else { ".txt" })
        .tempfile()
        .map_err(|e| e.to_string())?;
    let (mut player, backend) = if let Some(wave) = wave {
        file.write_all(&wave).map_err(|e| e.to_string())?;
        let mut player = Command::new("/usr/bin/afplay");
        player.arg(file.path());
        (player, "Kokoro")
    } else {
        file.write_all(text.as_bytes()).map_err(|e| e.to_string())?;
        let mut player = Command::new("/usr/bin/say");
        if cyrillic {
            player.args(["-v", "Milena"]);
        }
        player.arg("-f").arg(file.path());
        (player, "macOS")
    };
    let mut child = player
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .spawn()
        .map_err(|e| e.to_string())?;
    let deadline = Instant::now() + Duration::from_secs(30);
    loop {
        if active.load(Ordering::SeqCst) != job.generation || Instant::now() >= deadline {
            let _ = child.kill();
            let _ = child.wait();
            return Err("Voice playback interrupted".into());
        }
        match child.try_wait() {
            Ok(Some(status)) if status.success() => break,
            Ok(Some(_)) => return Err("Voice playback failed".into()),
            Ok(None) => std::thread::sleep(Duration::from_millis(35)),
            Err(error) => {
                let _ = child.kill();
                let _ = child.wait();
                return Err(error.to_string());
            }
        }
    }
    if job.ambient {
        // Leave room for the recorder to emit and discard the speaker echo.
        std::thread::sleep(Duration::from_millis(950));
    }
    Ok(backend)
}
