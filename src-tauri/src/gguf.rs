//! On-demand llama.cpp vision on a private Unix socket, using existing content-addressed weights.
use serde_json::{json, Value};
use std::{io::Read,path::{Path, PathBuf}};
#[cfg(test)]
use reqwest::Client;
#[cfg(test)]
use std::{process::{Child, Command, Stdio}, sync::{atomic::{AtomicBool, Ordering}, Arc, Mutex}, time::{Duration, Instant}};

pub const MODEL: &str = "qwen3.5:4b";
pub(crate) const RECIPE: &str = include_str!("../../scripts/recipes/local-gguf.json");
#[derive(serde::Deserialize)]
struct Asset { file: String, bytes: u64 }
#[derive(serde::Deserialize)]
struct Package { repo: String, revision: String, model: Asset, projector: Asset }
static PACKAGE: std::sync::LazyLock<Package> = std::sync::LazyLock::new(||
    serde_json::from_str(RECIPE).expect("bundled GGUF recipe"));
pub const URL: &str = "http://localhost/v1/chat/completions";

pub(crate) fn runner() -> Option<PathBuf> {
    let home = PathBuf::from(std::env::var_os("HOME")?);
    let installed =
        home.join("Library/Application Support/Whisperpunk/Engine/llama-b12776/llama-server");
    std::env::var_os("WHISPERPUNK_LLAMA_SERVER")
        .map(PathBuf::from)
        .into_iter()
        .chain([
            installed,
            "/opt/homebrew/bin/llama-server".into(),
            "/usr/local/bin/llama-server".into(),
            home.join(".unsloth/llama.cpp/build/bin/llama-server"),
        ])
        .find(|p| p.is_file())
}

fn snapshot(cache: &Path) -> PathBuf {
    cache.join(format!("models--{}", PACKAGE.repo.replace('/', "--")))
        .join("snapshots").join(&PACKAGE.revision)
}

fn weights(cache: &Path) -> Option<(PathBuf, PathBuf)> {
    let dir = snapshot(cache);
    let resolve = |asset: &Asset| -> Option<PathBuf> {
        let path = dir.join(&asset.file);
        let mut f = std::fs::File::open(&path).ok()?;
        let mut magic = [0; 4];
        f.read_exact(&mut magic).ok()?;
        (f.metadata().ok()?.len() == asset.bytes && &magic == b"GGUF").then_some(path)
    };
    Some((resolve(&PACKAGE.model)?, resolve(&PACKAGE.projector)?))
}
pub(crate) fn catalog_in(cache: &Path) -> Option<Value> {
    weights(cache)?;
    let available = cfg!(unix) && runner().is_some();
    Some(
        json!({"id":MODEL,"runtime":"gguf","source":"Selflayer · Unsloth Qwen","quant":"Q4_K_M",
        "bytes":PACKAGE.model.bytes+PACKAGE.projector.bytes,"canSelect":available,"availability":if available{"Installed"}else{"Runner missing"}}),
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Write;

    #[test]
    fn shared_snapshot_requires_both_complete_gguf_files() {
        let cache = tempfile::tempdir().unwrap();
        let dir = snapshot(cache.path());
        std::fs::create_dir_all(&dir).unwrap();
        let make = |asset: &Asset, header: &[u8]| {
            let mut f = std::fs::File::create(dir.join(&asset.file)).unwrap();
            f.write_all(header).unwrap();
            f.set_len(asset.bytes).unwrap();
        };
        make(&PACKAGE.model, b"GGUF");
        assert!(weights(cache.path()).is_none());
        make(&PACKAGE.projector, b"oops");
        assert!(weights(cache.path()).is_none());
        make(&PACKAGE.projector, b"GGUF");
        let (model, projector) = weights(cache.path()).unwrap();
        assert_ne!(model, projector);
        std::fs::write(projector, b"GGUF").unwrap();
        assert!(weights(cache.path()).is_none());
    }
}

#[cfg(test)]
mod legacy {
use super::*;
pub struct Server {
    child: Mutex<Option<Child>>,
    directory: Option<tempfile::TempDir>,
    pub client: Client,
    ready: AtomicBool,
}
impl Drop for Server {
    fn drop(&mut self) {
        if let Some(mut child) = self
            .child
            .get_mut()
            .unwrap_or_else(|e| e.into_inner())
            .take()
        {
            drop(child.stdin.take());
            let directory = self.directory.take();
            std::thread::spawn(move || {
                let _ = child.wait();
                drop(directory);
            });
        }
    }
}
impl Server {
    #[cfg(unix)]
    fn start() -> Result<Self, String> {
        use std::os::unix::fs::PermissionsExt;
        if crate::models::cache_dir().and_then(|cache| catalog_in(&cache)).is_none_or(|v| v["canSelect"] != true) {
            return Err(
                "Install the 4B GGUF weights, vision projector and llama.cpp runner in Models."
                    .into(),
            );
        }
        let directory = tempfile::Builder::new()
            .prefix("wp-llama-")
            .tempdir()
            .map_err(|e| e.to_string())?;
        std::fs::set_permissions(directory.path(), std::fs::Permissions::from_mode(0o700))
            .map_err(|e| e.to_string())?;
        let socket = directory.path().join("chat.sock");
        let client = Client::builder()
            .no_proxy()
            .redirect(reqwest::redirect::Policy::none())
            .unix_socket(socket.clone())
            .read_timeout(Duration::from_secs(90))
            .timeout(Duration::from_secs(180))
            .build()
            .map_err(|e| e.to_string())?;
        let me = std::env::current_exe().map_err(|e| e.to_string())?;
        #[cfg(test)]
        let me = std::env::var_os("WHISPERPUNK_TEST_GGUF_APP")
            .map(PathBuf::from)
            .unwrap_or(me);
        let child = Command::new(me)
            .arg("--serve-gguf")
            .arg(socket)
            .stdin(Stdio::piped())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .spawn()
            .map_err(|e| e.to_string())?;
        Ok(Self {
            child: Mutex::new(Some(child)),
            directory: Some(directory),
            client,
            ready: AtomicBool::new(false),
        })
    }
    #[cfg(not(unix))]
    fn start() -> Result<Self, String> {
        Err("Managed GGUF needs Unix sockets.".into())
    }

    fn running(&self) -> bool {
        self.child
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .as_mut()
            .is_some_and(|p| matches!(p.try_wait(), Ok(None)))
    }
}

#[derive(Default)]
pub struct Engine(Mutex<Option<Arc<Server>>>);
impl Engine {
    pub fn residency(&self) -> &'static str {
        let held=self.0.lock().unwrap_or_else(|e|e.into_inner());
        match held.as_ref() {
            Some(server) if server.running() => {
                if server.ready.load(Ordering::Acquire) { "resident" } else { "loading" }
            }
            _ => "cold",
        }
    }
    pub fn release(&self) {
        self.0.lock().unwrap_or_else(|e| e.into_inner()).take();
    }
    pub async fn acquire(&self) -> Result<Arc<Server>, String> {
        let server = {
            let mut held = self.0.lock().unwrap_or_else(|e| e.into_inner());
            if held.as_ref().is_none_or(|s| !s.running()) {
                *held = Some(Arc::new(Server::start()?));
            }
            held.as_ref().unwrap().clone()
        };
        let since = Instant::now();
        while since.elapsed() < Duration::from_secs(90) && server.running() {
            if server
                .client
                .get("http://localhost/health")
                .timeout(Duration::from_secs(1))
                .send()
                .await
                .is_ok_and(|r| r.status().is_success())
            {
                server.ready.store(true,Ordering::Release);
                return Ok(server);
            }
            tokio::time::sleep(Duration::from_millis(100)).await;
        }
        let mut held = self.0.lock().unwrap_or_else(|e| e.into_inner());
        if held.as_ref().is_some_and(|s| Arc::ptr_eq(s, &server)) {
            held.take();
        }
        Err("The 4B vision runner could not start. Check its package in Models.".into())
    }
}

}
#[cfg(test)]
pub use legacy::Engine;
