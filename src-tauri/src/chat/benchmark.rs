//! A user-started check on generated inputs, reusing the same local engines as chat.
use super::{stream, ChatState, Config, Message};
use base64::{engine::general_purpose::STANDARD, Engine};
use serde_json::{json, Value};
use std::{
    collections::hash_map::DefaultHasher,
    hash::{Hash, Hasher},
    path::{Path, PathBuf},
    sync::{Arc, Mutex},
    time::{Instant, UNIX_EPOCH},
};

pub fn model(runtime: &str) -> Result<&'static str, String> {
    match runtime {
        "gguf" | "studio" => Ok(super::STUDIO_COMPACT),
        "unsloth" => Ok(super::STUDIO_VISION),
        _ => Err("Choose a Selflayer local engine to run a check.".into()),
    }
}

const FIXTURE_VERSION: u8 = 2;
const FIXTURE: &[u8] = include_bytes!("../../../scripts/fixtures/history-two-codes.png");

pub async fn measure(state: &ChatState, runtime: &str) -> Result<Value, String> {
    let _guard = state
        .measuring
        .try_lock()
        .map_err(|_| "Another model check is running.")?;
    let engine = engine_stamp(runtime).ok_or("The selected engine is unavailable for testing.")?;
    run_fixtures(state, runtime, &engine).await
}

async fn run_fixtures(state: &ChatState, runtime: &str, engine: &str) -> Result<Value, String> {
    let model = model(runtime)?;
    let config = Config {
        runtime: "studio".into(),
        model: model.into(),
        prompt: "Answer with exactly the requested value, without formatting.".into(),
        ..Config::default()
    };
    let image = format!("data:image/png;base64,{}", STANDARD.encode(FIXTURE));
    let fixtures = [
        (
            "screenshot",
            "Read the build tag in the screenshot.",
            "LIME-742",
            Some(image),
        ),
        (
            "code",
            "What does Python print? print(sum([2,4,7][1:]))",
            "11",
            None,
        ),
        (
            "russian",
            "Ответь только последним словом списка: мост, клён, маяк.",
            "маяк",
            None,
        ),
    ];
    let mut samples = Vec::new();
    for (name, prompt, expected, image) in fixtures {
        if state
            .active
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .is_some()
        {
            return Err("Finish the current chat reply before running a model check.".into());
        }
        let input = [Message {
            role: "user".into(),
            content: prompt.into(),
            image,
        }];
        let began = Instant::now();
        let output = Arc::new(Mutex::new((None, String::new())));
        let received = output.clone();
        let delta = move |part: &str| {
            let mut out = received.lock().unwrap_or_else(|e| e.into_inner());
            if !part.is_empty() {
                out.0
                    .get_or_insert_with(|| began.elapsed().as_millis() as u64);
            }
            out.1.push_str(part);
        };
        stream(config.url()?, &config, &input, delta).await?;
        let result = output.lock().unwrap_or_else(|e| e.into_inner());
        let first = result.0.ok_or("The model produced no visible text.")?;
        let answer = result.1.trim();
        samples.push(
            json!({"task":name, "correct":answer.to_lowercase()==expected.to_lowercase(),
            "expected":expected,"observed":answer.chars().take(120).collect::<String>(),
            "firstMs":first,"totalMs":began.elapsed().as_millis() as u64}),
        );
    }
    Ok(
        json!({"model":model,"runtime":runtime,"fixture":FIXTURE_VERSION,"engine":engine,"samples":samples,
        "checkedAt":std::time::SystemTime::now().duration_since(UNIX_EPOCH).unwrap_or_default().as_secs()}),
    )
}

// Invalidate a rating when the actual runner or the pinned model changes. Only read metadata
// here so opening Models never starts an interpreter or reads gigabytes of weights.
fn engine_stamp(runtime: &str) -> Option<String> {
    let mut hash = DefaultHasher::new();
    model(runtime).ok()?.hash(&mut hash);
    stamp_files(vec![PathBuf::from("/Applications/Unsloth.app/Contents/Info.plist")],hash)
}

fn stamp_files(mut files: Vec<PathBuf>, mut hash: DefaultHasher) -> Option<String> {
    files.sort();
    for file in files {
        let path = file.canonicalize().ok()?;
        let info = path.metadata().ok()?;
        (
            path,
            info.len(),
            info.modified().ok()?.duration_since(UNIX_EPOCH).ok()?,
        )
            .hash(&mut hash);
    }
    Some(format!("{:016x}", hash.finish()))
}

pub fn save(directory: &Path, result: &Value) -> Result<(), String> {
    let runtime = result["runtime"].as_str().ok_or("Missing check runtime.")?;
    model(runtime)?;
    let hardware = std::fs::read(directory.join("model-hardware.json"))
        .ok()
        .and_then(|s| serde_json::from_slice::<Value>(&s).ok())
        .ok_or("This Mac’s hardware profile is unavailable.")?;
    let folder = directory.join("ModelChecks");
    std::fs::create_dir_all(&folder).map_err(|e| e.to_string())?;
    let mut tmp = tempfile::NamedTempFile::new_in(&folder).map_err(|e| e.to_string())?;
    serde_json::to_writer(&mut tmp, &json!({"hardware":hardware,"check":result}))
        .map_err(|e| e.to_string())?;
    tmp.persist(folder.join(format!("{runtime}.json")))
        .map_err(|e| e.to_string())?;
    Ok(())
}

pub fn previous(directory: &Path, runtime: &str, hardware: &Value) -> Option<Value> {
    existing(directory, runtime, hardware, &engine_stamp(runtime)?)
}

fn existing(directory: &Path, runtime: &str, hardware: &Value, engine: &str) -> Option<Value> {
    let id = model(runtime).ok()?;
    let raw = std::fs::read(
        directory
            .join("ModelChecks")
            .join(format!("{runtime}.json")),
    )
    .ok()?;
    let mut record: Value = serde_json::from_slice(&raw).ok()?;
    let check = record["check"].take();
    (hardware.is_object()
        && record["hardware"] == *hardware
        && check["engine"] == engine
        && check["fixture"] == FIXTURE_VERSION
        && check["runtime"] == runtime
        && check["model"] == id)
        .then_some(check)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn stale_measurements_require_a_fresh_check() {
        let dir = tempfile::tempdir().unwrap();
        let hardware = json!({"chip":"Example","unified_memory_bytes":42000});
        std::fs::write(dir.path().join("model-hardware.json"), hardware.to_string()).unwrap();
        let binary = dir.path().join("runner");
        std::fs::write(&binary, "first build").unwrap();
        let fingerprint = || stamp_files(vec![binary.clone()], DefaultHasher::new()).unwrap();
        let original = fingerprint();
        let result = json!({"engine":original, "runtime":"gguf", "model":super::super::STUDIO_COMPACT, "fixture":FIXTURE_VERSION});
        save(dir.path(), &result).unwrap();
        assert_eq!(
            existing(dir.path(), "gguf", &hardware, &original),
            Some(result.clone())
        );
        assert!(existing(dir.path(), "gguf", &json!({"chip":"Changed"}), &original).is_none());
        std::fs::write(&binary, "second build").unwrap();
        assert!(existing(dir.path(), "gguf", &hardware, &fingerprint()).is_none());
        let mut legacy = result;
        legacy.as_object_mut().unwrap().remove("engine");
        save(dir.path(), &legacy).unwrap();
        assert!(existing(dir.path(), "gguf", &hardware, &original).is_none());
        assert!(existing(dir.path(), "../outside", &hardware, &original).is_none());
    }
}
