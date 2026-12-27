use objc2_app_kit::{
    NSApplicationDidChangeScreenParametersNotification, NSEvent as MouseEvent, NSEventMask,
    NSWindowCollectionBehavior as Behavior, NSWindowSharingType, NSWindowStyleMask, NSWorkspace,
    NSWorkspaceActiveSpaceDidChangeNotification, NSWorkspaceDidActivateApplicationNotification,
};
use objc2_foundation::{NSNotificationCenter, NSNotificationName, NSOperationQueue};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::{cell::RefCell, ptr::NonNull};
use tauri::window::{Effect, EffectState, EffectsBuilder};
use tauri::{AppHandle, Manager, Emitter};
use tauri_nspanel::{tauri_panel, ManagerExt, WebviewWindowExt};

mod recording;
pub(crate) use recording::queue_update as update_recording;

static VISIBLE: AtomicBool = AtomicBool::new(false);
static COMPANION_HOVER: AtomicBool = AtomicBool::new(false);
static SCREEN_CHANGE: AtomicU64 = AtomicU64::new(0);
type ScreenObserver = (
    Retained<NSNotificationCenter>,
    Retained<ProtocolObject<dyn NSObjectProtocol>>,
);
thread_local! {
    static MOUSE_MONITORS: RefCell<Vec<Retained<AnyObject>>> = const { RefCell::new(Vec::new()) };
    static SCREEN_OBSERVERS: RefCell<Vec<ScreenObserver>> = const { RefCell::new(Vec::new()) };
}

static LIVE_GLASS: AtomicBool = AtomicBool::new(true);

pub fn set_live_glass(app: &AppHandle, enabled: bool) {
    LIVE_GLASS.store(enabled, Ordering::Relaxed);
    launcher_lens(app);
    activity_lens(app);
    update_recording(app);
}

extern "C" {
    fn sl_lens(window: *const std::ffi::c_void, kind: i32, x: f64, y: f64, w: f64, h: f64);
}

fn lens(panel: &objc2_app_kit::NSPanel, kind: i32, rect: [f64; 4]) {
    let [x, y, w, h] = if LIVE_GLASS.load(Ordering::Relaxed) { rect } else { [0.; 4] };
    // All callers run on the AppKit main thread and retain the panel for this call.
    unsafe { sl_lens(std::ptr::from_ref(panel).cast(), kind, x, y, w, h) }
}

pub fn launcher_lens(app: &AppHandle) {
    let handle = app.clone();
    let _ = app.run_on_main_thread(move || {
        if let Ok(panel) = handle.get_webview_panel("launcher") {
            let size = panel.as_panel().frame().size;
            lens(panel.as_panel(), 0, [0.,0.,size.width,size.height]);
        }
    });
}

pub fn activity_lens(app: &AppHandle) {
    let handle = app.clone();
    let _ = app.run_on_main_thread(move || {
        if let Ok(panel) = handle.get_webview_panel("companion") {
            let inputs = handle.state::<crate::response_input::InputRegions>();
            let card = inputs.companion.lock().unwrap().iter().find(|r| r.width > 100.).copied();
            lens(panel.as_panel(), 1, card.map_or([0.;4], |r| [r.x,r.y,r.width,r.height]));
        }
    });
}

fn update_response_input(app: &AppHandle) {
    for label in ["chat", "island", "companion"] {
        let Ok(panel) = app.get_webview_panel(label) else {
            continue;
        };
        if !panel.is_visible() {
            continue;
        }
        // Finish clicks, text selections and window drags in their original window.
        if MouseEvent::pressedMouseButtons() != 0 && !panel.as_panel().ignoresMouseEvents() {
            continue;
        }
        let frame = panel.as_panel().frame();
        let cursor = MouseEvent::mouseLocation();
        let regions = app.state::<crate::response_input::InputRegions>();
        let regions = if label == "chat" {
            &regions.controls
        } else if label == "companion" {
            &regions.companion
        } else {
            &regions.hud_controls
        };
        let regions = regions.lock().unwrap_or_else(|e| e.into_inner());
        let controls = crate::response_input::interactive(
            &regions,
            cursor.x - frame.origin.x,
            frame.origin.y + frame.size.height - cursor.y,
            frame.size.width,
            frame.size.height,
            label == "chat",
        );
        if panel.as_panel().ignoresMouseEvents() == controls {
            panel.set_ignores_mouse_events(!controls);
        }
        if label == "companion" {
            let hover = controls || recording::hover(cursor.x, cursor.y);
            if COMPANION_HOVER.swap(hover, Ordering::Relaxed) != hover {
                let _ = app.emit_to(label, "island-hover", hover);
            }
        }
    }
}
pub fn layout_island(app: &AppHandle, height: f64) {
    recording::layout(app, height);
}
pub fn refresh_response_input(app: &AppHandle) {
    let handle = app.clone();
    let _ = app.run_on_main_thread(move || update_response_input(&handle));
}
fn start_mouse_monitors(app: &AppHandle) {
    let mask = NSEventMask::MouseMoved
        | NSEventMask::LeftMouseDragged
        | NSEventMask::RightMouseDragged
        | NSEventMask::LeftMouseDown
        | NSEventMask::LeftMouseUp
        | NSEventMask::ScrollWheel;
    let handle = app.clone();
    let global = block2::RcBlock::new(move |_: NonNull<MouseEvent>| update_response_input(&handle));
    let handle = app.clone();
    let local = block2::RcBlock::new(move |event: NonNull<MouseEvent>| {
        update_response_input(&handle);
        event.as_ptr()
    });
    MOUSE_MONITORS.with(|monitors| {
        let mut monitors = monitors.borrow_mut();
        if let Some(monitor) =
            MouseEvent::addGlobalMonitorForEventsMatchingMask_handler(mask, &global)
        {
            monitors.push(monitor);
        }
        // Return the original event; this monitor never consumes OS input.
        if let Some(monitor) =
            unsafe { MouseEvent::addLocalMonitorForEventsMatchingMask_handler(mask, &local) }
        {
            monitors.push(monitor);
        }
    });
}
pub fn stop_mouse_monitors() {
    MOUSE_MONITORS.with(|monitors| {
        for monitor in monitors.borrow_mut().drain(..) {
            unsafe {
                MouseEvent::removeMonitor(&monitor);
            }
        }
    });
}

tauri_panel! {
    panel!(WhisperpunkIsland {
        config: {
            can_become_key_window: false,
            can_become_main_window: false,
            is_floating_panel: true
        }
    })
    panel!(WhisperpunkLauncher {
        config: {
            can_become_key_window: true,
            can_become_main_window: false,
            is_floating_panel: true
        }
    })
    panel!(WhisperpunkResponse {
        config: {
            can_become_key_window: true,
            can_become_main_window: false,
            is_floating_panel: true
        }
    })
}
pub fn init(app: &AppHandle) -> tauri::Result<()> {
    if let Some(window) = app.get_webview_window("launcher") {
        let panel = window.to_panel::<WhisperpunkLauncher>()?;
        panel.set_style_mask(NSWindowStyleMask::NonactivatingPanel);
        panel.set_level(25);
        panel.set_becomes_key_only_if_needed(false);
        panel.set_hides_on_deactivate(false);
        panel.set_collection_behavior(
            Behavior::CanJoinAllSpaces
                | Behavior::FullScreenAuxiliary
                | Behavior::CanJoinAllApplications
                | Behavior::IgnoresCycle,
        );
        panel.as_panel().setSharingType(NSWindowSharingType::None);
        panel.hide();
    }
    if let Some(window) = app.get_webview_window("chat") {
        let panel = window.to_panel::<WhisperpunkResponse>()?;
        panel.as_panel().setSharingType(NSWindowSharingType::None);
        panel.set_style_mask(NSWindowStyleMask::NonactivatingPanel | NSWindowStyleMask::Resizable);
        panel.set_transparent(true);
        let frame = panel.as_panel().frame();
        crate::diagnostic(
            app,
            &format!(
                "Response panel width={} height={} opaque={} background_alpha={}",
                frame.size.width,
                frame.size.height,
                panel.as_panel().isOpaque(),
                panel.as_panel().backgroundColor().alphaComponent()
            ),
        );
        panel.set_level(3);
        panel.set_hides_on_deactivate(false);
        // Passive showing never makes it key; a deliberate click must let WKWebView type.
        panel.set_becomes_key_only_if_needed(false);
        panel.set_ignores_mouse_events(true);
        panel.as_panel().setAcceptsMouseMovedEvents(true);
        panel.set_collection_behavior(
            Behavior::CanJoinAllSpaces | Behavior::FullScreenAuxiliary | Behavior::IgnoresCycle,
        );
        panel.hide();
    }
    start_mouse_monitors(app);
    for label in ["island","companion"] {
        let Some(window) = app.get_webview_window(label) else {continue};
        let panel = window.to_panel::<WhisperpunkIsland>()?;
        panel.as_panel().setSharingType(NSWindowSharingType::None);
        panel.set_style_mask(NSWindowStyleMask::NonactivatingPanel);
        panel.set_transparent(true);
        panel.set_has_shadow(false);
        panel.set_level(if label=="companion" {28} else {27}); // Transcript above the native camera surface.
        panel.set_hides_on_deactivate(false);
        panel.set_ignores_mouse_events(true);
        panel.as_panel().setAcceptsMouseMovedEvents(true);
        panel.set_collection_behavior(
            Behavior::CanJoinAllSpaces
                | Behavior::FullScreenAuxiliary
                | Behavior::CanJoinAllApplications
                | Behavior::IgnoresCycle,
        );
        panel.hide();
        if label=="island" {recording::init();}
    }
    if let Some(window) = app.get_webview_window("chat") {
        apply_glass(&window, 21.);
    }
    Ok(())
}

fn apply_glass(window: &tauri::WebviewWindow, radius: f64) {
    let result = window.set_effects(
        EffectsBuilder::new()
            .effects([Effect::LiquidGlassRegular, Effect::Popover])
            .radius(radius)
            .state(EffectState::Active)
            .build(),
    );
    if let Err(error) = result {
        crate::diagnostic(
            window.app_handle(),
            &format!("Glass material unavailable for {}: {error}", window.label()),
        );
    }
}
pub fn start_island(app: &AppHandle) {
    let handle = app.clone();
    let handler = block2::RcBlock::new(move |_: NonNull<NSNotification>| place_island(&handle));
    let workspace = NSWorkspace::sharedWorkspace().notificationCenter();
    let observers: [(Retained<NSNotificationCenter>, &NSNotificationName); 3] = unsafe {
        [
            (
                workspace.clone(),
                NSWorkspaceActiveSpaceDidChangeNotification,
            ),
            (workspace, NSWorkspaceDidActivateApplicationNotification),
            (
                NSNotificationCenter::defaultCenter(),
                NSApplicationDidChangeScreenParametersNotification,
            ),
        ]
    };
    SCREEN_OBSERVERS.with(|stored| {
        for (center, name) in observers {
            let observer = unsafe {
                center.addObserverForName_object_queue_usingBlock(
                    Some(name),
                    None,
                    Some(&NSOperationQueue::mainQueue()),
                    &handler,
                )
            };
            stored.borrow_mut().push((center, observer));
        }
    });
    place_island(app);
}
pub fn stop_island() {
    SCREEN_OBSERVERS.with(|stored| {
        for (center, observer) in stored.borrow_mut().drain(..) {
            unsafe { center.removeObserver((*observer).as_ref()) };
        }
    });
}
fn place_island(app: &AppHandle) {
    // All AppKit measurements are in global points. Only multi-display setups
    // need an off-thread AX lookup to find the focused document.
    let request = SCREEN_CHANGE.fetch_add(1, Ordering::Relaxed) + 1;
    if !recording::place(app, None) {
        return;
    }
    let handle = app.clone();
    std::thread::spawn(move || {
        let center = crate::mac_actions::active_display_center().ok();
        let target = handle.clone();
        let _ = handle.run_on_main_thread(move || {
            if request == SCREEN_CHANGE.load(Ordering::Relaxed) {
                let center = center.unwrap_or_else(|| {
                    let cursor = MouseEvent::mouseLocation();
                    (cursor.x, cursor.y)
                });
                recording::place(&target, Some(center));
            }
        });
    });
}
pub fn show_response(app: &AppHandle) {
    let handle = app.clone();
    let _ = app.run_on_main_thread(move || {
        if let Ok(panel) = handle.get_webview_panel("chat") {
            panel.order_front_regardless();
            update_response_input(&handle);
        }
    });
}
pub fn show(app: &AppHandle, visible: bool) {
    VISIBLE.store(visible, Ordering::Relaxed);
    update_recording(app);
}
