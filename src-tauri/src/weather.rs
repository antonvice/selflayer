use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::time::{Duration, Instant};
use tauri::{Manager, WebviewWindow};
use tokio::sync::Mutex;

#[derive(Clone, Deserialize, Serialize, PartialEq)]
pub struct City {
    name: String,
    latitude: f64,
    longitude: f64,
}

#[cfg(target_os = "macos")]
async fn locate(authorize: bool) -> Result<(f64, f64), String> {
    extern "C" {
        fn sl_weather_location(ask: bool, reply: &block2::Block<dyn Fn(f64, f64, i32)>);
    }
    let (send, receive) = tokio::sync::oneshot::channel();
    {
        let sender = std::sync::Mutex::new(Some(send));
        let callback = block2::RcBlock::new(move |lat: f64, lon: f64, code: i32| {
            if let Some(tx) = sender.lock().unwrap().take() {
                let _ = tx.send((lat, lon, code));
            }
        });
        // The native function copies the block before dispatching to AppKit.
        unsafe { sl_weather_location(authorize, &callback) };
    }
    match receive.await {
        Ok((lat, lon, 0)) => Ok((lat, lon)),
        Ok((_, _, 1)) => Err("permission".into()),
        Ok((_, _, 2)) => Err("denied".into()),
        _ => Err("location".into()),
    }
}

#[cfg(not(target_os = "macos"))]
async fn locate(_: bool) -> Result<(f64, f64), String> {
    Err("location".into())
}

async fn fetch(url: reqwest::Url) -> Result<Value, String> {
    // Never forward request URLs (which contain location data) in errors.
    reqwest::Client::new()
        .get(url)
        .timeout(Duration::from_secs(8))
        .send()
        .await
        .and_then(|r| r.error_for_status())
        .map_err(|_| "offline")?
        .json()
        .await
        .map_err(|_| "offline".into())
}

async fn places(query: &str) -> Result<Vec<City>, String> {
    if !(2..=100).contains(&query.chars().count()) {
        return Err("Enter a city name.".into());
    }
    let mut url =
        reqwest::Url::parse("https://geocoding-api.open-meteo.com/v1/search?count=6&language=en")
            .unwrap();
    url.query_pairs_mut().append_pair("name", query);
    let data = fetch(url).await?;
    Ok(data["results"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(|item| {
            let mut parts = ["name", "admin1", "country_code"]
                .iter()
                .filter_map(|k| item[*k].as_str())
                .collect::<Vec<_>>();
            parts.dedup();
            Some(City {
                name: parts.join(", "),
                latitude: item["latitude"].as_f64()?,
                longitude: item["longitude"].as_f64()?,
            })
        })
        .collect())
}

#[tauri::command]
pub async fn weather_places(window: WebviewWindow, query: String) -> Result<Vec<City>, String> {
    if window.label() != "widgets" {
        return Err("Widgets only".into());
    }
    places(query.trim()).await
}

async fn forecast(lat: f64, lon: f64) -> Result<Value, String> {
    if !(-90.0..=90.0).contains(&lat) || !(-180.0..=180.0).contains(&lon) {
        return Err("location".into());
    }
    let mut url = reqwest::Url::parse(concat!(
        "https://api.open-meteo.com/v1/forecast?timezone=auto&forecast_days=2",
        "&current=temperature_2m,apparent_temperature,weather_code,is_day",
        "&hourly=temperature_2m,weather_code,precipitation_probability,is_day",
        "&daily=temperature_2m_max,temperature_2m_min"
    ))
    .unwrap();
    url.query_pairs_mut()
        .append_pair("latitude", &lat.to_string())
        .append_pair("longitude", &lon.to_string());
    let data = fetch(url).await?;
    if !data["current"]["temperature_2m"].is_number() || !data["current"]["time"].is_string() {
        return Err("offline".into());
    }
    Ok(json!({"current":data["current"], "hourly":data["hourly"], "daily":data["daily"]}))
}

// One in-memory forecast shared by both windows. Automatic fixes are never persisted.
static CACHE: Mutex<Option<(Instant, Option<City>, Value)>> = Mutex::const_new(None);
#[tauri::command]
pub async fn island_weather(
    window: WebviewWindow,
    city: Option<City>,
    authorize: bool,
    refresh: bool,
) -> Result<Value, String> {
    if !matches!(window.label(), "companion" | "widgets") {
        return Err("Island only".into());
    }
    let mut cache = CACHE.lock().await;
    if let Some((stamp, key, data)) = &*cache {
        if !refresh && *key == city && stamp.elapsed() < Duration::from_secs(900) {
            return Ok(data.clone());
        }
    }
    let (lat, lon) = match &city {
        Some(c) => (c.latitude, c.longitude),
        None => locate(authorize).await.map_err(|reason| {
            crate::diagnostic(
                window.app_handle(),
                &format!("Island weather location: {reason}"),
            );
            reason
        })?,
    };
    let data = forecast(lat, lon).await?;
    crate::diagnostic(window.app_handle(), "Island weather forecast ready");
    *cache = Some((Instant::now(), city, data.clone()));
    Ok(data)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[tokio::test]
    async fn invalid_locations_never_request_weather() {
        assert!(places("x").await.is_err());
        assert!(forecast(91., 0.).await.is_err());
        assert!(forecast(0., f64::NAN).await.is_err());
    }

    #[tokio::test]
    #[ignore = "requires Open-Meteo network access"]
    async fn city_forecast() {
        let berlin = places("Berlin").await.unwrap().remove(0);
        assert!(berlin.name.starts_with("Berlin"));
        let data = forecast(berlin.latitude, berlin.longitude).await.unwrap();
        assert!(data["hourly"]["time"].as_array().unwrap().len() >= 46);
        assert!(data["daily"]["temperature_2m_max"][0].is_number());
        assert!(data.get("latitude").is_none());
    }
}
