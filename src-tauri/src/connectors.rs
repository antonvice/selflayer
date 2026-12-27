// Studio can approve an exact GET. Other surfaces can only read a saved projection by ID.
use reqwest::{Client, Url};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::{
    collections::BTreeMap,
    net::Ipv4Addr,
    path::Path,
    sync::Arc,
    time::{Duration, Instant},
};
use tauri::{Manager, WebviewWindow};
use tokio::sync::Mutex;

type Result<T> = std::result::Result<T, String>;
const DIRECTORY: &str = "https://api.apis.guru/v2/list.json";
const SERVICE: &str = "com.antonvice.murmur.widget-connectors";
const MB: usize = 1024 * 1024;
const DENIED: &str = "Use a public HTTPS address on port 443, without credentials or fragments.";
const NO_DATA: &str = "The server didn’t return usable JSON.";
#[derive(Clone, Copy, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "lowercase")]
pub enum Auth {
    Public,
    Bearer,
    Key,
}
#[derive(Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Field {
    path: String,
    label: String,
}
#[derive(Clone, Serialize, Deserialize)]
struct Connector {
    id: String,
    name: String,
    url: String,
    auth: Auth,
    minutes: u64,
    fields: Vec<Field>,
}
struct Preview {
    id: String,
    url: String,
    auth: Auth,
    at: Instant,
    values: Value,
}
static PREVIEW: Mutex<Option<Preview>> = Mutex::const_new(None);
// One in-flight read per approved source, shared by the island and editor.
type Cached = Arc<Mutex<Option<(Instant, Result<Value>)>>>;
static CACHE: Mutex<BTreeMap<String, Cached>> = Mutex::const_new(BTreeMap::new());
static WRITER: Mutex<()> = Mutex::const_new(());
static INDEX: Mutex<Option<(Instant, Vec<Value>)>> = Mutex::const_new(None);

#[derive(Deserialize)]
#[serde(tag = "op", rename_all = "snake_case", deny_unknown_fields)]
pub enum Action {
    Directory {
        query: String,
    },
    Discover {
        url: String,
    },
    Preview {
        url: String,
        auth: Auth,
        secret: String,
    },
    Approve {
        ticket: String,
        name: String,
        fields: Vec<Field>,
        minutes: u64,
        secret: String,
    },
    List,
    Read {
        id: String,
    },
    Revoke {
        id: String,
    },
}

fn public(ip: Ipv4Addr) -> bool {
    !matches!(
        ip.octets(),
        [0 | 10 | 127, ..]
            | [100, 64..=127, ..]
            | [169, 254, ..]
            | [172, 16..=31, ..]
            | [192, 0, 0 | 2, _]
            | [192, 88, 99, _]
            | [192, 168, ..]
            | [198, 18 | 19, ..]
            | [198, 51, 100, _]
            | [203, 0, 113, _]
            | [224..=255, ..]
    )
}
fn sensitive(key: &str) -> bool {
    let key: String = key
        .chars()
        .filter(char::is_ascii_alphanumeric)
        .collect::<String>()
        .to_ascii_lowercase();
    [
        "token",
        "secret",
        "password",
        "apikey",
        "authorization",
        "signature",
        "cookie",
        "credential",
        "privatekey",
    ]
    .iter()
    .any(|k| key.contains(k))
        || matches!(key.as_str(), "key" | "auth" | "sig" | "accesskey" | "appid")
}
fn endpoint(raw: &str) -> Result<Url> {
    if raw.len() > 2048
        || raw
            .chars()
            .any(|c| c.is_control() || matches!(c, '\\' | '{' | '}'))
    {
        return Err(DENIED.into());
    }
    let url = Url::parse(raw).map_err(|_| DENIED)?;
    let host = url.domain().ok_or(DENIED)?;
    if url.scheme() != "https"
        || url.port().is_some()
        || url.fragment().is_some()
        || url.password().is_some()
        || !url.username().is_empty()
        || !host.contains('.')
        || host.ends_with('.')
        || [".local", ".internal", ".localhost", ".home.arpa"]
            .iter()
            .any(|s| host.ends_with(s))
    {
        return Err(DENIED.into());
    }
    if url.query_pairs().any(|(k, _)| sensitive(&k)) {
        return Err("Keep credentials out of the URL. Choose a header instead.".into());
    }
    Ok(url)
}
async fn fetch(raw: &str, auth: Auth, secret: &str, limit: usize) -> Result<Value> {
    let url = endpoint(raw)?;
    let host = url.domain().ok_or(DENIED)?;
    if auth != Auth::Public
        && (secret.is_empty()
            || secret.len() > 4096
            || !secret.bytes().all(|b| b.is_ascii_graphic()))
    {
        return Err("Enter the API credential without spaces.".into());
    }
    // Resolve once and bind the actual TLS connection to the checked addresses.
    let addrs: Vec<_> =
        tokio::time::timeout(Duration::from_secs(4), tokio::net::lookup_host((host, 443)))
            .await
            .map_err(|_| "DNS lookup timed out.")?
            .map_err(|_| "Couldn’t resolve the API host.")?
            .filter(|a| a.is_ipv4())
            .collect();
    if addrs.is_empty()
        || addrs
            .iter()
            .any(|a| !matches!(a.ip(),std::net::IpAddr::V4(ip) if public(ip)))
    {
        return Err("This connector requires a public IPv4 host.".into());
    }
    let client = Client::builder()
        .https_only(true)
        .no_proxy()
        .redirect(reqwest::redirect::Policy::none())
        .resolve_to_addrs(host, &addrs)
        .timeout(Duration::from_secs(18))
        .build()
        .map_err(|_| "Cannot open HTTPS.")?;
    let req = client
        .get(url)
        .header("Accept", "application/json")
        .header("User-Agent", "Selflayer-Widgets/1");
    let req = match auth {
        Auth::Public => req,
        Auth::Bearer => req.bearer_auth(secret),
        Auth::Key => req.header("X-API-Key", secret),
    };
    let mut response = req
        .send()
        .await
        .map_err(|_| "Couldn’t reach the HTTPS endpoint.")?;
    if !response.status().is_success() {
        return Err(format!(
            "API returned HTTP {}. Redirects are disabled.",
            response.status().as_u16()
        ));
    }
    let mut bytes = Vec::new();
    while let Some(chunk) = response.chunk().await.map_err(|_| NO_DATA)? {
        if bytes.len() + chunk.len() > limit {
            return Err(format!("Response exceeds {} MB.", limit / MB));
        }
        bytes.extend_from_slice(&chunk);
    }
    serde_json::from_slice(&bytes).map_err(|_| NO_DATA.into())
}
fn text(v: &Value, n: usize) -> String {
    v.as_str().unwrap_or_default().chars().take(n).collect()
}
async fn directory(query: &str) -> Result<Value> {
    let mut index = INDEX.lock().await;
    if index
        .as_ref()
        .is_none_or(|(at, _)| at.elapsed().as_secs() > 86400)
    {
        let data = fetch(DIRECTORY, Auth::Public, "", 16 * MB).await?;
        let mut items = Vec::new();
        for (id, api) in data.as_object().ok_or(NO_DATA)? {
            let v = &api["versions"][api["preferred"].as_str().unwrap_or_default()];
            let url = text(&v["swaggerUrl"], 1024);
            if !url.starts_with("https://api.apis.guru/v2/specs/") {
                continue;
            }
            items.push(
                json!({"id":id,"name":text(&v["info"]["title"],96),"url":url,
                "tags":v["info"]["x-apisguru-categories"]}),
            );
        }
        *index = Some((Instant::now(), items));
    }
    let query = query.to_lowercase();
    Ok(Value::Array(
        index
            .as_ref()
            .unwrap()
            .1
            .iter()
            .filter(|item| {
                let name = item.to_string().to_lowercase();
                query.split_whitespace().all(|term| name.contains(term))
            })
            .take(24)
            .cloned()
            .collect(),
    ))
}
fn scalar(value: &Value) -> Option<Value> {
    match value {
        Value::String(_) => Some(json!(text(value, 240))),
        Value::Bool(_) | Value::Number(_) => Some(value.clone()),
        _ => None,
    }
}
fn sample(v: &Value, path: &str, depth: u8, out: &mut serde_json::Map<String, Value>) {
    if depth > 9 || out.len() >= 120 || path.len() > 384 {
        return;
    }
    if let Some(value) = scalar(v) {
        out.insert(path.to_owned(), value);
        return;
    }
    if let Some(obj) = v.as_object() {
        for (key, value) in obj.iter().take(200) {
            if !sensitive(key) && !key.chars().any(char::is_control) {
                let key = key.replace('~', "~0").replace('/', "~1");
                sample(value, &format!("{path}/{key}"), depth + 1, out);
            }
        }
    } else if let Some(rows) = v.as_array() {
        for (i, row) in rows.iter().take(5).enumerate() {
            sample(row, &format!("{path}/{i}"), depth + 1, out);
        }
    }
}

fn load(path: &Path) -> Result<Vec<Connector>> {
    match std::fs::read(path) {
        Ok(bytes) => {
            serde_json::from_slice(&bytes).map_err(|_| "Cannot read connector permissions.".into())
        }
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(vec![]),
        _ => Err("Couldn’t open connector permissions.".into()),
    }
}
fn save(path: &Path, all: &[Connector]) -> Result<()> {
    let err = "Couldn’t save connector permissions.";
    let mut file = tempfile::NamedTempFile::new_in(path.parent().unwrap()).map_err(|_| err)?;
    serde_json::to_writer(&mut file, all).map_err(|_| err)?;
    file.as_file().sync_all().map_err(|_| err)?;
    file.persist(path).map_err(|_| err)?;
    Ok(())
}
#[cfg(target_os = "macos")]
fn credential(c: &Connector, write: Option<&str>) -> Result<String> {
    use security_framework::passwords::{
        delete_generic_password, get_generic_password, set_generic_password,
    };
    let error = "Check access to this connector in Keychain.";
    let account = format!("{}:{}", c.id, c.url);
    match write {
        Some("") => {
            if let Err(e) = delete_generic_password(SERVICE, &account) {
                if e.code() != -25300 {
                    return Err(error.into());
                }
            }
        }
        Some(value) => {
            set_generic_password(SERVICE, &account, value.as_bytes()).map_err(|_| error)?
        }
        None => {
            return String::from_utf8(get_generic_password(SERVICE, &account).map_err(|_| error)?)
                .map_err(|_| error.into())
        }
    }
    Ok(String::new())
}
#[cfg(not(target_os = "macos"))]
fn credential(_: &Connector, _: Option<&str>) -> Result<String> {
    Err("Keychain requires macOS.".into())
}

fn project(c: &Connector, values: &Value) -> Value {
    let rows = c
        .fields
        .iter()
        .map(|f| json!({"label":f.label,"value":values.get(&f.path)}))
        .collect::<Vec<_>>();
    json!({"updated":std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap_or_default().as_secs(),"name":c.name,"host":Url::parse(&c.url).ok().and_then(|u|u.domain().map(str::to_owned)),"rows":rows})
}
fn check_fields(fields: &[Field], values: &Value) -> Result<()> {
    if !(1..=5).contains(&fields.len())
        || fields.iter().any(|f| {
            values.get(&f.path).is_none() || f.label.trim().is_empty() || f.label.len() > 120
        })
    {
        return Err("Choose one to five preview fields with labels.".into());
    }
    Ok(())
}

async fn read(path: &Path, id: &str) -> Result<Value> {
    let gone = "Connection revoked. Choose a source in Widgets.";
    let c = load(path)?.into_iter().find(|c| c.id == id).ok_or(gone)?;
    let cache = CACHE.lock().await.entry(id.to_owned()).or_default().clone();
    let mut cache = cache.lock().await;
    if !load(path)?.iter().any(|v| v.id == id) {
        return Err(gone.into());
    }
    if let Some((at, data)) = cache.as_ref() {
        let ttl = if data.is_err() {
            60
        } else {
            c.minutes.saturating_mul(60)
        };
        if at.elapsed().as_secs() < ttl {
            return data.clone();
        }
    }
    let result = refresh(&c).await;
    if !load(path)?.iter().any(|v| v.id == id) {
        return Err(gone.into());
    }
    *cache = Some((Instant::now(), result.clone()));
    result
}

async fn refresh(c: &Connector) -> Result<Value> {
    let key = if c.auth == Auth::Public {
        String::new()
    } else {
        credential(&c, None)?
    };
    let data = fetch(&c.url, c.auth, &key, MB).await?;
    let mut values = json!({});
    for f in &c.fields {
        if let Some(v) = data.pointer(&f.path).and_then(scalar) {
            if key.is_empty() || !v.as_str().is_some_and(|s| s.contains(&key)) {
                values[&f.path] = v;
            }
        }
    }
    Ok(project(c, &values))
}

#[tauri::command]
pub async fn widget_connector(window: WebviewWindow, action: Action) -> Result<Value> {
    let path = window
        .state::<crate::RuntimeDirectory>()
        .0
        .join("widget-connectors.json");
    if window.label() != "widgets"
        && !(window.label() == "companion" && matches!(action, Action::Read { .. }))
    {
        return Err("Open the widget editor to manage connections.".into());
    }
    dispatch(&path, action).await
}

async fn dispatch(path: &Path, action: Action) -> Result<Value> {
    match action {
        Action::Directory { query } => directory(&query).await,
        Action::Discover { url } => {
            let doc = fetch(&url, Auth::Public, "", 6 * MB).await?;
            if !doc["paths"].is_object()
                || (!doc["openapi"].is_string() && !doc["swagger"].is_string())
            {
                return Err("Expected an OpenAPI or Swagger JSON document.".into());
            }
            Ok(doc)
        }
        Action::Preview { url, auth, secret } => {
            let url = endpoint(&url)?.to_string();
            let data = fetch(&url, auth, &secret, MB).await?;
            let mut fields = serde_json::Map::new();
            sample(&data, "", 0, &mut fields);
            // A callsign may not be broadcasting when its widget is set up.
            if url.starts_with("https://api.adsb.lol/v2/callsign/") && data["ac"].is_array() {
                for field in ["flight", "alt_baro", "gs", "lat", "lon"] {
                    fields
                        .entry(format!("/ac/0/{field}"))
                        .or_insert(Value::Null);
                }
            }
            if !secret.is_empty() {
                fields.retain(|k, v| {
                    !k.contains(&secret) && !v.as_str().is_some_and(|s| s.contains(&secret))
                });
            }
            if fields.is_empty() {
                return Err("No displayable fields found in the response.".into());
            }
            let ticket = uuid::Uuid::new_v4().simple().to_string();
            let values = Value::Object(fields);
            let result = json!({"ticket":ticket,"values":values,"url":url});
            *PREVIEW.lock().await = Some(Preview {
                id: ticket,
                url,
                auth,
                at: Instant::now(),
                values,
            });
            tauri::async_runtime::spawn(async {
                tokio::time::sleep(Duration::from_secs(301)).await;
                let mut pending = PREVIEW.lock().await;
                if pending
                    .as_ref()
                    .is_some_and(|p| p.at.elapsed().as_secs() >= 300)
                {
                    *pending = None;
                }
            });
            Ok(result)
        }
        Action::Approve {
            ticket,
            name,
            fields,
            minutes,
            secret,
        } => {
            let mut pending = PREVIEW.lock().await;
            let p = pending
                .as_ref()
                .filter(|p| p.id == ticket && p.at.elapsed().as_secs() < 300)
                .ok_or("Preview expired. Test this endpoint again.")?;
            check_fields(&fields, &p.values)?;
            if name.trim().is_empty()
                || name.chars().count() > 60
                || ![1, 5, 15, 60].contains(&minutes)
            {
                return Err("Check the source name and refresh interval.".into());
            }
            let _lock = WRITER.lock().await;
            let mut all = load(path)?;
            let c = Connector {
                id: p.id.clone(),
                name: name.trim().to_owned(),
                url: p.url.clone(),
                auth: p.auth,
                fields,
                minutes,
            };
            if c.auth != Auth::Public {
                if secret.is_empty()
                    || secret.len() > 4096
                    || !secret.bytes().all(|b| b.is_ascii_graphic())
                {
                    return Err("Check the credential.".into());
                }
                credential(&c, Some(&secret))?;
            }
            all.push(c.clone());
            if let Err(error) = save(path, &all) {
                if c.auth != Auth::Public {
                    let _ = credential(&c, Some(""));
                }
                return Err(error);
            }
            CACHE.lock().await.insert(
                c.id.clone(),
                Arc::new(Mutex::new(Some((p.at, Ok(project(&c, &p.values)))))),
            );
            *pending = None;
            Ok(json!(c))
        }
        Action::List => Ok(json!(load(path)?)),
        Action::Read { id } => read(path, &id).await,
        Action::Revoke { id } => {
            let _lock = WRITER.lock().await;
            let mut all = load(path)?;
            if let Some(i) = all.iter().position(|c| c.id == id) {
                let c = all.remove(i);
                if c.auth != Auth::Public {
                    credential(&c, Some(""))?;
                }
                save(path, &all)?;
            }
            CACHE.lock().await.remove(&id);
            Ok(Value::Null)
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn public_only() {
        for ip in [
            "127.0.0.1",
            "169.254.169.254",
            "10.0.0.1",
            "192.168.0.2",
            "172.31.2.1",
            "100.64.1.1",
            "224.1.1.2",
            "198.18.0.1",
        ] {
            assert!(!public(ip.parse().unwrap()));
        }
        for url in [
            "http://a.io",
            "https://user:pass@a.io",
            "https://localhost",
            "https://a.local",
            "https://[::1]",
            "https://2130706433",
            "https://a.io:8443",
            "https://a.io/?api_key=123",
            "https://a.io/?%74oken=test",
        ] {
            assert!(endpoint(url).is_err(), "{url}");
        }
        assert!(endpoint("https://api.example.com/data?symbol=BTC").is_ok());
    }
    #[test]
    fn selected_fields_only() {
        let data = json!({"items":[{"a/b~":17}],"token":"do not copy","extra":10});
        let mut out = serde_json::Map::new();
        sample(&data, "", 0, &mut out);
        assert_eq!(out.len(), 2);
        let values = Value::Object(out);
        let mut c = Connector {
            id: "demo".into(),
            name: "Metrics".into(),
            minutes: 5,
            url: "https://api.example.org/usage".into(),
            auth: Auth::Public,
            fields: vec![Field {
                path: "/items/0/a~1b~0".into(),
                label: "Requests".into(),
            }],
        };
        check_fields(&c.fields, &values).unwrap();
        assert_eq!(
            project(&c, &values)["rows"],
            json!([{"label":"Requests","value":17}])
        );
        c.fields[0].path = "/token".into();
        assert!(check_fields(&c.fields, &values).is_err());
        let temp = tempfile::tempdir().unwrap();
        let file = temp.path().join("connections.json");
        save(&file, &[c]).unwrap();
        assert_eq!(load(&file).unwrap().len(), 1);
        save(&file, &[]).unwrap();
        assert!(load(&file).unwrap().is_empty());
    }
    #[cfg(target_os = "macos")]
    #[test]
    #[ignore = "creates and deletes one temporary synthetic Keychain item"]
    fn synthetic_keychain() {
        let mut c = Connector {
            id: uuid::Uuid::new_v4().simple().to_string(),
            name: "Temporary test".into(),
            url: "https://api.example.org/unit".into(),
            auth: Auth::Key,
            fields: vec![],
            minutes: 5,
        };
        credential(&c, Some("synthetic-value")).unwrap();
        let result = credential(&c, None);
        c.url.push('2');
        let changed = credential(&c, None);
        c.url.pop();
        credential(&c, Some("")).unwrap();
        assert_eq!(result.unwrap(), "synthetic-value");
        assert!(changed.is_err());
        assert!(credential(&c, None).is_err());
    }
    #[tokio::test]
    #[ignore = "accesses public API metadata and public examples"]
    async fn public_apis() {
        assert!(!directory("github")
            .await
            .unwrap()
            .as_array()
            .unwrap()
            .is_empty());
        let file = tempfile::tempdir().unwrap();
        let path = &file.path().join("test.json");
        let sample = dispatch(
            path,
            Action::Preview {
                url: "https://api.coinbase.com/v2/prices/BTC-USD/spot".into(),
                auth: Auth::Public,
                secret: String::new(),
            },
        )
        .await
        .unwrap();
        let approve = |field: &str| Action::Approve {
            ticket: sample["ticket"].as_str().unwrap().into(),
            name: "BTC".into(),
            minutes: 5,
            fields: vec![Field {
                path: field.into(),
                label: "Coin".into(),
            }],
            secret: String::new(),
        };
        assert!(dispatch(path, approve("/not-in-preview")).await.is_err());
        let c = dispatch(path, approve("/data/base")).await.unwrap();
        let id = c["id"].as_str().unwrap().to_owned();
        assert!(dispatch(path, approve("/data/base")).await.is_err());
        for _ in 0..2 {
            let result = read(path, &id).await.unwrap();
            assert_eq!(result["rows"], json!([{"label":"Coin","value":"BTC"}]));
            CACHE.lock().await.remove(&id);
        }
        dispatch(path, Action::Revoke { id: id.clone() })
            .await
            .unwrap();
        assert!(read(path, &id).await.is_err());
        let flight = fetch(
            "https://api.adsb.lol/v2/callsign/BAW117",
            Auth::Public,
            "",
            MB,
        )
        .await
        .unwrap();
        assert!(flight["ac"].is_array());
    }
}
