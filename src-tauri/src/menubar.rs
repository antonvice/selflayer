use crate::{SpeechResidency, Status};
use std::sync::Mutex;
use tauri::{
    menu::{Menu, MenuItem},
    tray::TrayIconBuilder,
    AppHandle, Manager,
};

struct TrayStatus(Mutex<(String, u8)>);
fn icon(residency: u8) -> tauri::image::Image<'static> {
    const MARK: tauri::image::Image<'_> = tauri::include_image!("icons/menu-mark.png");
    let mut pixels = MARK.rgba().to_vec();
    for y in 28..37 {
        for x in 32..41 {
            let radius = (x as f64 - 36.).hypot(y as f64 - 32.);
            let disk = (4.0 - radius).clamp(0., 1.);
            let ring = disk - (2.25 - radius).clamp(0., 1.);
            let alpha = if residency == 2 || (residency == 1 && x < 36) {
                disk
            } else {
                ring
            };
            let pixel = &mut pixels[(y * 44 + x) * 4 + 3];
            *pixel = (*pixel).max((alpha * 255.) as u8);
        }
    }
    tauri::image::Image::new_owned(pixels, 44, 44)
}
pub fn init(app: &AppHandle) -> tauri::Result<()> {
    let home = MenuItem::with_id(app, "launcher", "Menu", true, None::<&str>)?;
    let keys = MenuItem::with_id(app, "shortcuts", "Keyboard Shortcuts…", true, None::<&str>)?;
    let quit = MenuItem::with_id(app, "quit", "Quit Selflayer", true, None::<&str>)?;
    let menu = Menu::with_items(app, &[&home, &keys, &quit])?;
    app.manage(TrayStatus(Mutex::new((String::new(), 0))));
    TrayIconBuilder::with_id("whisperpunk")
        .icon(icon(0))
        .icon_as_template(true)
        .tooltip("Selflayer")
        .menu(&menu)
        .on_menu_event(|app, event| match event.id.as_ref() {
            "launcher" => crate::launcher::open(app),
            "shortcuts" => {
                if let Err(e) =
                    crate::chat::show_settings(app, Some(crate::finish::HelpPage::Shortcuts))
                {
                    crate::diagnostic(app, &e);
                }
            }
            "quit" => app.exit(0),
            _ => (),
        })
        .build(app)?;
    Ok(())
}
pub fn profile(app: &AppHandle, _name: &str, mark: &str) {
    if let Some(tray) = app.tray_by_id("whisperpunk") {
        let _ = tray.set_title(Some(mark));
    }
}
pub fn update(app: &AppHandle, status: &Status) {
    let Some(state) = app.try_state::<TrayStatus>() else {
        return;
    };
    let (residency, warmth) = match status.speech_residency {
        SpeechResidency::Loading => (1, "Loading"),
        SpeechResidency::Warm => (2, "Warm"),
        SpeechResidency::Cold => (0, "Cold"),
    };
    let permission = if status.accessible {
        ""
    } else {
        " · Accessibility needed"
    };
    let text = format!(
        "Selflayer · Nemotron {warmth} · {}{permission}",
        status.phase
    );
    let mut last = state.0.lock().unwrap_or_else(|e| e.into_inner());
    if last.0 == text {
        return;
    }
    if let Some(tray) = app.tray_by_id("whisperpunk") {
        if last.1 != residency {
            let _ = tray.set_icon(Some(icon(residency)));
            let _ = tray.set_icon_as_template(true);
        }
        let _ = tray.set_tooltip(Some(&text));
    }
    *last = (text, residency);
}
