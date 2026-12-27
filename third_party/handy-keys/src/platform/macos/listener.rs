//! macOS keyboard listener using CGEventTap

use std::cell::Cell;
use std::ffi::c_void;
use std::ptr::NonNull;
use std::sync::atomic::AtomicBool;
use std::sync::mpsc::{self, Receiver, Sender};
use std::sync::{Arc, Mutex};
use std::thread::{self, JoinHandle};

use objc2_core_foundation::{CFMachPort, CFRetained, CFRunLoop, CFRunLoopSource};
use objc2_core_graphics::{
    CGEvent, CGEventField, CGEventFlags, CGEventMask, CGEventTapCallBack, CGEventTapLocation,
    CGEventTapOptions, CGEventTapPlacement, CGEventTapProxy, CGEventType,
};

use crate::error::{Error, Result};
use crate::platform::state::{BlockingHotkeys, ListenerState};
use crate::types::{Key, KeyEvent, Modifiers};

use super::keycode::{flags_have_alpha_shift, flags_have_fn, keycode_to_key, keycode_to_modifier};
use super::permissions::check_accessibility;

/// The tap thread's run loop, handed back to the public listener so Drop can
/// stop it. CFRunLoop is one of the documented thread-safe CF types; objc2
/// doesn't mark it Send, hence the wrapper.
pub(crate) struct TapRunLoop(CFRetained<CFRunLoop>);

unsafe impl Send for TapRunLoop {}

impl TapRunLoop {
    /// Stop the tap thread's run loop. Callable from any thread.
    ///
    /// A bare CFRunLoopStop only affects a loop that is currently between
    /// entry and exit — the stop flag lives in per-run data that is reset on
    /// every entry — so a stop landing in the gap between the `running`
    /// check and CFRunLoopRun entering would be silently lost and the tap
    /// thread would park forever. Enqueue the stop as a run-loop block
    /// instead: the block queue persists across entries, so the request
    /// executes either right away (after the wake-up) or at the next entry.
    /// Both behaviors verified empirically on macOS 26.5: a pre-entry
    /// CFRunLoopStop is a no-op, a pre-entry enqueued block stops the loop
    /// the moment it is entered.
    pub(crate) fn stop(&self) {
        let block = block2::StackBlock::new(|| {
            if let Some(rl) = CFRunLoop::current() {
                rl.stop();
            }
        });
        unsafe {
            self.0.perform_block(
                objc2_core_foundation::kCFRunLoopCommonModes.map(|m| m.as_ref()),
                Some(&block),
            );
        }
        self.0.wake_up();
    }
}

/// Internal listener state returned to KeyboardListener
pub(crate) struct MacOSListenerState {
    pub event_receiver: Receiver<KeyEvent>,
    pub thread_handle: Option<JoinHandle<()>>,
    pub running: Arc<AtomicBool>,
    pub blocking_hotkeys: Option<BlockingHotkeys>,
    pub run_loop: TapRunLoop,
}

/// Spawn a macOS keyboard listener using CGEventTap
pub(crate) fn spawn(blocking_hotkeys: Option<BlockingHotkeys>) -> Result<MacOSListenerState> {
    if !check_accessibility() {
        return Err(Error::AccessibilityNotGranted);
    }

    let (tx, rx) = mpsc::channel();
    let state = Arc::new(Mutex::new(ListenerState::new(tx, blocking_hotkeys.clone())));
    let running = Arc::new(AtomicBool::new(true));

    // Channel reporting event tap creation: the tap thread's run loop on
    // success (needed to stop it later), or an error message.
    let (init_tx, init_rx) = mpsc::channel::<std::result::Result<TapRunLoop, String>>();

    let thread_state = Arc::clone(&state);
    let thread_running = Arc::clone(&running);

    let handle = thread::spawn(move || {
        run_event_tap(thread_state, thread_running, init_tx);
    });

    // Wait for the event tap to be created
    let run_loop = match init_rx.recv() {
        Ok(Ok(run_loop)) => run_loop,
        Ok(Err(msg)) => {
            return Err(Error::EventTapCreationFailed(msg));
        }
        Err(_) => {
            return Err(Error::EventTapCreationFailed(
                "Event tap thread terminated unexpectedly".to_string(),
            ));
        }
    };

    Ok(MacOSListenerState {
        event_receiver: rx,
        thread_handle: Some(handle),
        running,
        blocking_hotkeys,
        run_loop,
    })
}

// Matches pasteText in native/actions/voice_extensions.swift. Own output must
// never become physical shortcut input (notably Cmd+V's synthetic flags).
const WHISPERPUNK_PASTE_TAG: i64 = 0x57504B50;

/// Read post-event state, rather than toggling a bit for every FlagsChanged.
/// Device-dependent masks are defined by Apple's IOLLEvent.h. Generic flags
/// remain the fallback for keyboards/remappers that omit side information.
fn modifiers_from_flags(
    previous: Modifiers,
    flags: CGEventFlags,
    changed: Option<Modifiers>,
) -> Modifiers {
    let mut next = Modifiers::empty();
    for (group, left, right, generic, left_mask, right_mask) in [
        (
            Modifiers::CMD,
            Modifiers::CMD_LEFT,
            Modifiers::CMD_RIGHT,
            CGEventFlags::MaskCommand,
            0x08,
            0x10,
        ),
        (
            Modifiers::SHIFT,
            Modifiers::SHIFT_LEFT,
            Modifiers::SHIFT_RIGHT,
            CGEventFlags::MaskShift,
            0x02,
            0x04,
        ),
        (
            Modifiers::CTRL,
            Modifiers::CTRL_LEFT,
            Modifiers::CTRL_RIGHT,
            CGEventFlags::MaskControl,
            0x01,
            0x2000,
        ),
        (
            Modifiers::OPT,
            Modifiers::OPT_LEFT,
            Modifiers::OPT_RIGHT,
            CGEventFlags::MaskAlternate,
            0x20,
            0x40,
        ),
    ] {
        if !flags.contains(generic) {
            continue;
        }
        if flags.0 & (left_mask | right_mask) != 0 {
            if flags.0 & left_mask != 0 {
                next.insert(left);
            }
            if flags.0 & right_mask != 0 {
                next.insert(right);
            }
        } else {
            let held = previous & group;
            next |= held;
            if let Some(bit) = changed.filter(|bit| group.intersects(*bit)) {
                next |= bit;
            } else if held.is_empty() {
                next |= left;
            }
        }
    }
    if flags_have_fn(flags) {
        next.insert(Modifiers::FN);
    }
    next
}

/// Propagate repaired releases to the manager as well as our own bitset.
/// Updating only the bitset leaves pressed_hotkeys latched forever.
fn update_modifiers(state: &mut ListenerState, next: Modifiers, changed: Option<Modifiers>) {
    let previous = state.current_modifiers;
    for bit in [
        Modifiers::CMD_LEFT,
        Modifiers::CMD_RIGHT,
        Modifiers::SHIFT_LEFT,
        Modifiers::SHIFT_RIGHT,
        Modifiers::CTRL_LEFT,
        Modifiers::CTRL_RIGHT,
        Modifiers::OPT_LEFT,
        Modifiers::OPT_RIGHT,
        Modifiers::FN,
    ] {
        if previous.contains(bit) && !next.contains(bit) {
            state.current_modifiers.remove(bit);
            let _ = state.event_sender.send(KeyEvent {
                modifiers: state.current_modifiers,
                key: None,
                is_key_down: false,
                changed_modifier: Some(bit),
            });
        }
    }
    state.current_modifiers = next;
    if let Some(bit) = changed.filter(|bit| !previous.contains(*bit) && next.contains(*bit)) {
        let _ = state.event_sender.send(KeyEvent {
            modifiers: next,
            key: None,
            is_key_down: true,
            changed_modifier: Some(bit),
        });
    }
}

/// Context handed to the event tap callback through the refcon pointer.
///
/// `tap` is filled in right after `CGEventTapCreate` returns. The callback and
/// `run_event_tap` execute on the same thread (callbacks only fire while that
/// thread runs its run loop), so a plain `Cell` is sound.
struct CallbackCtx {
    state: Arc<Mutex<ListenerState>>,
    tap: Cell<Option<NonNull<CFMachPort>>>,
}

/// The callback function for the event tap
///
/// Returns NULL to block the event, or the event pointer to pass it through.
unsafe extern "C-unwind" fn event_tap_callback(
    _proxy: CGEventTapProxy,
    event_type: CGEventType,
    event: NonNull<CGEvent>,
    user_info: *mut c_void,
) -> *mut CGEvent {
    // Safety: user_info is the CallbackCtx owned by run_event_tap
    let ctx = &*(user_info as *const CallbackCtx);

    // Handle tap-disable pseudo-events before touching the state lock: macOS
    // stops delivering real events until the tap is re-enabled, so recovery
    // must not depend on the mutex being healthy. Re-enabling from the
    // callback (rather than polling CGEventTapIsEnabled from the run loop) is
    // the Apple-documented pattern and avoids recurring WindowServer RPCs —
    // those leak kernel IPC vouchers and eventually panic the whole machine
    // (cjpais/Handy#1827).
    if matches!(
        event_type,
        CGEventType::TapDisabledByTimeout | CGEventType::TapDisabledByUserInput
    ) {
        if let Some(tap) = ctx.tap.get() {
            CGEvent::tap_enable(tap.as_ref(), true);
        }
        // Reconcile modifiers: we may have missed events while disabled.
        if let Ok(mut state) = ctx.state.lock() {
            state.consumed_keys.clear();
            update_modifiers(&mut state, Modifiers::empty(), None);
        }
        return event.as_ptr();
    }

    let cg_event = event.as_ref();
    if CGEvent::integer_value_field(Some(cg_event), CGEventField::EventSourceUserData)
        == WHISPERPUNK_PASTE_TAG
    {
        return event.as_ptr();
    }
    let flags = CGEvent::flags(Some(cg_event));

    let mut should_block = false;

    if let Ok(mut state) = ctx.state.lock() {
        // Reconcile tracked modifiers against OS flags for non-FlagsChanged events.
        // On FlagsChanged, flags reflect the state *after* the current change, so
        // reconciling would fight with the toggle logic.
        if event_type != CGEventType::FlagsChanged {
            let next = modifiers_from_flags(state.current_modifiers, flags, None);
            update_modifiers(&mut state, next, None);
        }

        // Build side-specific modifiers from internally tracked state + FN from flags
        let modifiers = if flags_have_fn(flags) {
            state.current_modifiers | Modifiers::FN
        } else {
            state.current_modifiers & !Modifiers::FN
        };

        match event_type {
            CGEventType::KeyDown => {
                let keycode = CGEvent::integer_value_field(
                    Some(cg_event),
                    CGEventField::KeyboardEventKeycode,
                ) as u16;

                // Skip keycodes we can't map (e.g. special function keys like
                // Mission Control's 0xA0, or the Globe key's configured action).
                // A key-less KeyEvent carries no usable information, and the
                // Windows/Linux backends already emit mapped keys only.
                let Some(key) = keycode_to_key(keycode) else {
                    return event.as_ptr();
                };

                let repeat = CGEvent::integer_value_field(
                    Some(cg_event),
                    CGEventField::KeyboardEventAutorepeat,
                ) != 0;
                should_block = state.consume_key(key, modifiers, true, repeat);
                if repeat {
                    return if should_block {
                        std::ptr::null_mut()
                    } else {
                        event.as_ptr()
                    };
                }
                let _ = state.event_sender.send(KeyEvent {
                    modifiers,
                    key: Some(key),
                    is_key_down: true,
                    changed_modifier: None,
                });
            }
            CGEventType::KeyUp => {
                let keycode = CGEvent::integer_value_field(
                    Some(cg_event),
                    CGEventField::KeyboardEventKeycode,
                ) as u16;

                // Skip unmapped keycodes (same as KeyDown)
                let Some(key) = keycode_to_key(keycode) else {
                    return event.as_ptr();
                };

                should_block = state.consume_key(key, modifiers, false, false);

                let _ = state.event_sender.send(KeyEvent {
                    modifiers,
                    key: Some(key),
                    is_key_down: false,
                    changed_modifier: None,
                });
            }
            CGEventType::FlagsChanged => {
                let keycode = CGEvent::integer_value_field(
                    Some(cg_event),
                    CGEventField::KeyboardEventKeycode,
                ) as u16;

                let changed_modifier = keycode_to_modifier(keycode);

                // Check if this is a lock key (e.g., Caps Lock) which comes through
                // as FlagsChanged but isn't a traditional modifier
                let lock_key = keycode_to_key(keycode);

                // Handle lock keys specially - they come through FlagsChanged
                // but don't change our tracked modifier state
                if let Some(key) = lock_key {
                    let is_key_down = flags_have_alpha_shift(flags);

                    should_block = state.should_block(modifiers, Some(key));

                    let _ = state.event_sender.send(KeyEvent {
                        modifiers,
                        key: Some(key),
                        is_key_down,
                        changed_modifier: None,
                    });
                } else {
                    let changed =
                        changed_modifier.or_else(|| (keycode == 0x3F).then_some(Modifiers::FN));
                    let next = modifiers_from_flags(state.current_modifiers, flags, changed);
                    update_modifiers(&mut state, next, changed);
                    should_block = state.should_block(next, None);
                }
            }
            // Mouse button events
            // Only report left/right clicks when modifiers are held (to avoid noise)
            CGEventType::LeftMouseDown if !modifiers.is_empty() => {
                let _ = state.event_sender.send(KeyEvent {
                    modifiers,
                    key: Some(Key::MouseLeft),
                    is_key_down: true,
                    changed_modifier: None,
                });
            }
            CGEventType::LeftMouseUp if !modifiers.is_empty() => {
                let _ = state.event_sender.send(KeyEvent {
                    modifiers,
                    key: Some(Key::MouseLeft),
                    is_key_down: false,
                    changed_modifier: None,
                });
            }
            CGEventType::RightMouseDown if !modifiers.is_empty() => {
                let _ = state.event_sender.send(KeyEvent {
                    modifiers,
                    key: Some(Key::MouseRight),
                    is_key_down: true,
                    changed_modifier: None,
                });
            }
            CGEventType::RightMouseUp if !modifiers.is_empty() => {
                let _ = state.event_sender.send(KeyEvent {
                    modifiers,
                    key: Some(Key::MouseRight),
                    is_key_down: false,
                    changed_modifier: None,
                });
            }
            // Pass through unmodified left/right clicks
            CGEventType::LeftMouseDown
            | CGEventType::LeftMouseUp
            | CGEventType::RightMouseDown
            | CGEventType::RightMouseUp => {}
            CGEventType::OtherMouseDown => {
                let button_number = CGEvent::integer_value_field(
                    Some(cg_event),
                    CGEventField::MouseEventButtonNumber,
                );
                let key = match button_number {
                    2 => Some(Key::MouseMiddle),
                    3 => Some(Key::MouseX1),
                    4 => Some(Key::MouseX2),
                    _ => None, // Unknown button
                };
                if let Some(key) = key {
                    let _ = state.event_sender.send(KeyEvent {
                        modifiers,
                        key: Some(key),
                        is_key_down: true,
                        changed_modifier: None,
                    });
                }
            }
            CGEventType::OtherMouseUp => {
                let button_number = CGEvent::integer_value_field(
                    Some(cg_event),
                    CGEventField::MouseEventButtonNumber,
                );
                let key = match button_number {
                    2 => Some(Key::MouseMiddle),
                    3 => Some(Key::MouseX1),
                    4 => Some(Key::MouseX2),
                    _ => None,
                };
                if let Some(key) = key {
                    let _ = state.event_sender.send(KeyEvent {
                        modifiers,
                        key: Some(key),
                        is_key_down: false,
                        changed_modifier: None,
                    });
                }
            }
            // TapDisabledByTimeout/TapDisabledByUserInput are handled (and
            // returned from) before the state lock above.
            _ => {}
        }
    }

    if should_block {
        // Block the event from reaching other applications
        std::ptr::null_mut()
    } else {
        // Pass the event through unchanged
        event.as_ptr()
    }
}

/// Run the event tap in a dedicated thread
fn run_event_tap(
    state: Arc<Mutex<ListenerState>>,
    running: Arc<AtomicBool>,
    init_tx: Sender<std::result::Result<TapRunLoop, String>>,
) {
    // Event types we want to monitor
    let event_mask: CGEventMask = (1 << CGEventType::KeyDown.0)
        | (1 << CGEventType::KeyUp.0)
        | (1 << CGEventType::FlagsChanged.0)
        // Mouse buttons
        | (1 << CGEventType::LeftMouseDown.0)
        | (1 << CGEventType::LeftMouseUp.0)
        | (1 << CGEventType::RightMouseDown.0)
        | (1 << CGEventType::RightMouseUp.0)
        | (1 << CGEventType::OtherMouseDown.0)
        | (1 << CGEventType::OtherMouseUp.0);

    // Callback context, handed to the tap as a raw refcon pointer
    let ctx_ptr = Box::into_raw(Box::new(CallbackCtx {
        state: Arc::clone(&state),
        tap: Cell::new(None),
    }));

    let callback: CGEventTapCallBack = Some(event_tap_callback);

    // The OS must enforce observation-only behavior when blocking is not requested.
    let options = if state
        .lock()
        .map(|s| s.blocking_hotkeys.is_some())
        .unwrap_or(false)
    {
        CGEventTapOptions::Default
    } else {
        CGEventTapOptions::ListenOnly
    };
    let install = |location| unsafe {
        CGEvent::tap_create(
            location,
            CGEventTapPlacement::HeadInsertEventTap,
            options,
            event_mask,
            callback,
            ctx_ptr as *mut c_void,
        )
    };
    // System shortcuts (including hold-Command-Space for Siri) can see the
    // physical chord before a session tap. Only consuming taps need this earlier stage.
    let tap: Option<CFRetained<CFMachPort>> = if options == CGEventTapOptions::Default {
        install(CGEventTapLocation::HIDEventTap)
            .or_else(|| install(CGEventTapLocation::SessionEventTap))
    } else {
        install(CGEventTapLocation::SessionEventTap)
    };

    let tap = match tap {
        Some(t) => t,
        None => {
            // Cleanup
            unsafe {
                drop(Box::from_raw(ctx_ptr));
            }
            let _ = init_tx.send(Err(
                "Failed to create event tap. Your terminal app may need accessibility permission in System Settings > Privacy & Security > Accessibility".to_string()
            ));
            return;
        }
    };

    // Give the callback the tap port so it can re-enable on TapDisabledBy*
    // pseudo-events. No race: callbacks only run on this thread's run loop,
    // which hasn't started yet.
    unsafe { (*ctx_ptr).tap.set(Some(NonNull::from(&*tap))) };

    // Create run loop source
    let source: Option<CFRetained<CFRunLoopSource>> =
        CFMachPort::new_run_loop_source(None, Some(&tap), 0);

    let source = match source {
        Some(s) => s,
        None => {
            unsafe {
                CFMachPort::invalidate(&tap);
                drop(Box::from_raw(ctx_ptr));
            }
            let _ = init_tx.send(Err("Failed to create run loop source".to_string()));
            return;
        }
    };

    // Get the current run loop and add the source
    let run_loop = CFRunLoop::current();

    // Unwrap the Option<CFRetained<CFRunLoop>> - current() should always succeed on a valid thread
    let run_loop = match run_loop {
        Some(rl) => rl,
        None => {
            unsafe {
                CFMachPort::invalidate(&tap);
                drop(Box::from_raw(ctx_ptr));
            }
            let _ = init_tx.send(Err("Failed to get current run loop".to_string()));
            return;
        }
    };

    run_loop.add_source(Some(&source), unsafe {
        objc2_core_foundation::kCFRunLoopCommonModes
    });
    CGEvent::tap_enable(&tap, true);

    // Signal successful initialization, handing back this thread's run loop
    // so KeyboardListener::drop can stop it.
    let _ = init_tx.send(Ok(TapRunLoop(run_loop.clone())));

    // Park in the run loop: no periodic wakeups, no watchdog. v0.3.2 cycled
    // CFRunLoopRunInMode every 100ms and polled CGEventTapIsEnabled each
    // pass; that RPC leaked kernel IPC vouchers until macOS panicked with
    // "Cannot grow ipc space beyond IVAC_ENTRIES_MAX" (cjpais/Handy#1827),
    // and even the bare 100ms cycling cost ~10 mach messages/sec. Tap
    // recovery is event-driven in event_tap_callback; shutdown goes through
    // TapRunLoop::stop. Guarded by `running` in case the loop returns
    // without a stop request; bail out if the tap's port died (e.g. the
    // accessibility permission was revoked) so we don't spin on a dead
    // source.
    while running.load(std::sync::atomic::Ordering::SeqCst) {
        CFRunLoop::run();

        if !CFMachPort::is_valid(&tap) {
            break;
        }
    }

    // Cleanup
    run_loop.remove_source(Some(&source), unsafe {
        objc2_core_foundation::kCFRunLoopCommonModes
    });
    CGEvent::tap_enable(&tap, false);
    CFMachPort::invalidate(&tap);
    unsafe {
        drop(Box::from_raw(ctx_ptr));
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::{Duration, Instant};

    use objc2_core_foundation::CFRunLoopTimer;

    #[test]
    fn launcher_consumes_repeats_and_release_after_command_lifts() {
        use crate::types::Key;
        let (tx, _) = std::sync::mpsc::channel();
        let keys = Arc::new(Mutex::new(
            ["cmd+space".parse().unwrap()].into_iter().collect(),
        ));
        let mut state = ListenerState::new(tx, Some(keys));
        let cmd = Modifiers::CMD_LEFT;
        let none = Modifiers::empty();
        assert!(state.consume_key(Key::Space, cmd, true, false));
        assert!(state.consume_key(Key::Space, cmd, true, true));
        assert!(state.consume_key(Key::Space, none, true, true));
        assert!(state.consume_key(Key::Space, none, false, false));
        assert!(!state.consume_key(Key::Space, none, true, false));
        assert!(!state.consume_key(Key::Space, cmd, true, true));
        assert!(!state.consume_key(Key::Space, cmd, false, false));
    }

    #[test]
    fn duplicate_command_flags_do_not_toggle_or_swap_sides() {
        let right = CGEventFlags(CGEventFlags::MaskCommand.0 | 0x10);
        let down = modifiers_from_flags(Modifiers::empty(), right, Some(Modifiers::CMD_RIGHT));
        assert_eq!(down, Modifiers::CMD_RIGHT);
        assert_eq!(
            modifiers_from_flags(down, right, Some(Modifiers::CMD_RIGHT)),
            down
        );
        let up = modifiers_from_flags(down, CGEventFlags(0), Some(Modifiers::CMD_RIGHT));
        assert_eq!(up, Modifiers::empty());
        assert_eq!(
            modifiers_from_flags(up, CGEventFlags(0), Some(Modifiers::CMD_RIGHT)),
            up
        );
    }

    #[test]
    fn both_command_keys_and_option_sides_follow_post_event_flags() {
        let both =
            CGEventFlags(CGEventFlags::MaskCommand.0 | CGEventFlags::MaskAlternate.0 | 0x18 | 0x40);
        let down = modifiers_from_flags(Modifiers::empty(), both, Some(Modifiers::CMD_RIGHT));
        assert_eq!(down, Modifiers::CMD | Modifiers::OPT_RIGHT);
        let left = CGEventFlags(CGEventFlags::MaskCommand.0 | 0x08);
        assert_eq!(
            modifiers_from_flags(down, left, Some(Modifiers::CMD_RIGHT)),
            Modifiers::CMD_LEFT
        );
        assert_eq!(
            modifiers_from_flags(
                Modifiers::empty(),
                CGEventFlags::MaskCommand,
                Some(Modifiers::CMD_RIGHT)
            ),
            Modifiers::CMD_RIGHT
        );
    }

    #[test]
    fn reconciliation_notifies_manager_of_missing_releases() {
        let (tx, rx) = mpsc::channel();
        let mut state = ListenerState::new(tx, None);
        state.current_modifiers = Modifiers::CMD_RIGHT | Modifiers::OPT_LEFT;
        update_modifiers(&mut state, Modifiers::empty(), None);
        let events: Vec<_> = rx.try_iter().collect();
        assert_eq!(events.len(), 2);
        assert!(events.iter().all(|event| !event.is_key_down));
        assert_eq!(events.last().unwrap().modifiers, Modifiers::empty());
        assert_eq!(state.current_modifiers, Modifiers::empty());
    }

    #[test]
    fn own_synthetic_paste_cannot_change_physical_modifiers() {
        let (tx, rx) = mpsc::channel();
        let ctx = CallbackCtx {
            state: Arc::new(Mutex::new(ListenerState::new(tx, None))),
            tap: Cell::new(None),
        };
        let event = CGEvent::new_keyboard_event(None, 9, true).unwrap();
        CGEvent::set_flags(Some(&event), CGEventFlags::MaskCommand);
        CGEvent::set_integer_value_field(
            Some(&event),
            CGEventField::EventSourceUserData,
            WHISPERPUNK_PASTE_TAG,
        );
        let returned = unsafe {
            event_tap_callback(
                std::ptr::null_mut(),
                CGEventType::KeyDown,
                NonNull::from(&*event),
                &ctx as *const _ as *mut c_void,
            )
        };
        assert_eq!(returned, NonNull::from(&*event).as_ptr());
        assert_eq!(
            ctx.state.lock().unwrap().current_modifiers,
            Modifiers::empty()
        );
        assert!(rx.try_recv().is_err());
    }

    #[test]
    fn fn_press_and_release_are_not_lost() {
        let (tx, rx) = mpsc::channel();
        let mut state = ListenerState::new(tx, None);
        let next = modifiers_from_flags(
            Modifiers::empty(),
            CGEventFlags::MaskSecondaryFn,
            Some(Modifiers::FN),
        );
        update_modifiers(&mut state, next, Some(Modifiers::FN));
        update_modifiers(&mut state, Modifiers::empty(), Some(Modifiers::FN));
        let events: Vec<_> = rx.try_iter().collect();
        assert_eq!(events.len(), 2);
        assert!(events[0].is_key_down && !events[1].is_key_down);
    }

    unsafe extern "C-unwind" fn noop_timer(_timer: *mut CFRunLoopTimer, _info: *mut c_void) {}

    /// The stop request must survive being issued before the run loop has
    /// been entered. A bare CFRunLoopStop is lost in that window (the stop
    /// flag lives in per-run data reset on entry), which would park the tap
    /// thread forever and hang KeyboardListener::drop. Needs no
    /// accessibility permission, so it runs everywhere including CI.
    #[test]
    fn stop_requested_before_run_entry_is_not_lost() {
        let (tx, rx) = mpsc::channel();
        let handle = thread::spawn(move || {
            let rl = CFRunLoop::current().expect("thread has a run loop");

            // A far-future timer keeps the mode non-empty so run_in_mode
            // actually blocks instead of returning Finished immediately.
            let timer = unsafe {
                CFRunLoopTimer::new(
                    None,
                    objc2_core_foundation::CFAbsoluteTimeGetCurrent() + 3600.0,
                    0.0,
                    0,
                    0,
                    Some(noop_timer),
                    std::ptr::null_mut(),
                )
            }
            .expect("create timer");
            rl.add_timer(Some(&timer), unsafe {
                objc2_core_foundation::kCFRunLoopDefaultMode
            });

            tx.send(TapRunLoop(rl.clone())).unwrap();

            // Guarantee the main thread's stop lands while this thread is
            // provably outside the run loop.
            thread::sleep(Duration::from_millis(200));

            let started = Instant::now();
            // Bounded run: if the stop request was lost this returns at the
            // 5s timeout and the elapsed assertion below fails, instead of
            // hanging the test.
            CFRunLoop::run_in_mode(
                unsafe { objc2_core_foundation::kCFRunLoopDefaultMode },
                5.0,
                false,
            );
            started.elapsed()
        });

        let run_loop = rx.recv().expect("run loop handle");
        run_loop.stop(); // lands before the thread enters the run loop

        let elapsed = handle.join().expect("tap thread panicked");
        assert!(
            elapsed < Duration::from_secs(2),
            "stop issued before run-loop entry was lost; loop ran for {elapsed:?}"
        );
    }

    unsafe extern "C-unwind" fn noop_callback(
        _proxy: CGEventTapProxy,
        _event_type: CGEventType,
        event: NonNull<CGEvent>,
        _user_info: *mut c_void,
    ) -> *mut CGEvent {
        event.as_ptr()
    }

    /// A real (listen-only) event tap, or None when the test runner has no
    /// accessibility permission (CI, unprivileged terminals) — tests skip.
    fn create_test_tap() -> Option<CFRetained<CFMachPort>> {
        if !check_accessibility() {
            eprintln!("SKIPPED: accessibility permission not granted to the test runner");
            return None;
        }
        unsafe {
            CGEvent::tap_create(
                CGEventTapLocation::SessionEventTap,
                CGEventTapPlacement::HeadInsertEventTap,
                CGEventTapOptions::ListenOnly,
                1 << CGEventType::KeyDown.0,
                Some(noop_callback),
                std::ptr::null_mut(),
            )
        }
    }

    fn make_ctx(tap: &CFRetained<CFMachPort>) -> CallbackCtx {
        let (tx, _rx) = mpsc::channel();
        CallbackCtx {
            state: Arc::new(Mutex::new(ListenerState::new(tx, None))),
            tap: Cell::new(Some(NonNull::from(&**tap))),
        }
    }

    fn deliver_tap_disabled(ctx: &CallbackCtx, event_type: CGEventType) {
        let event = CGEvent::new(None).expect("failed to create CGEvent");
        let returned = unsafe {
            event_tap_callback(
                std::ptr::null_mut(),
                event_type,
                NonNull::from(&*event),
                ctx as *const CallbackCtx as *mut c_void,
            )
        };
        assert_eq!(
            returned,
            NonNull::from(&*event).as_ptr(),
            "pseudo-events must be passed through, not blocked"
        );
    }

    /// Recovery is event-driven now (no polling watchdog): receiving a
    /// TapDisabledBy* pseudo-event must re-enable the tap from the callback.
    #[test]
    fn tap_disabled_pseudo_event_reenables_tap() {
        let Some(tap) = create_test_tap() else { return };

        for event_type in [
            CGEventType::TapDisabledByTimeout,
            CGEventType::TapDisabledByUserInput,
        ] {
            let ctx = make_ctx(&tap);
            CGEvent::tap_enable(&tap, false);
            assert!(!CGEvent::tap_is_enabled(&tap));

            deliver_tap_disabled(&ctx, event_type);

            assert!(
                CGEvent::tap_is_enabled(&tap),
                "callback must re-enable the tap after {event_type:?}"
            );
        }
    }

    /// Re-enabling must not depend on the state mutex being healthy: a
    /// poisoned mutex (a panic on some other thread holding it) must not
    /// leave the tap permanently dead.
    #[test]
    fn tap_reenabled_even_with_poisoned_state_mutex() {
        let Some(tap) = create_test_tap() else { return };

        let ctx = make_ctx(&tap);
        let state = Arc::clone(&ctx.state);
        let _ = thread::spawn(move || {
            let _guard = state.lock().unwrap();
            panic!("poison the listener state mutex");
        })
        .join();
        assert!(ctx.state.lock().is_err(), "mutex should be poisoned");

        CGEvent::tap_enable(&tap, false);
        assert!(!CGEvent::tap_is_enabled(&tap));

        deliver_tap_disabled(&ctx, CGEventType::TapDisabledByTimeout);

        assert!(
            CGEvent::tap_is_enabled(&tap),
            "re-enable must happen even when the state lock is unusable"
        );
    }

    /// The pseudo-event handler must reconcile modifier state (the original
    /// purpose of PR #4): stale tracked modifiers with no physically-held
    /// keys must be cleared.
    #[test]
    fn tap_disabled_pseudo_event_reconciles_modifiers() {
        let Some(tap) = create_test_tap() else { return };

        let ctx = make_ctx(&tap);
        ctx.state.lock().unwrap().current_modifiers = Modifiers::CTRL_LEFT | Modifiers::SHIFT_RIGHT;

        deliver_tap_disabled(&ctx, CGEventType::TapDisabledByTimeout);

        // No modifier keys are physically held while tests run, so
        // reconciliation against OS flags must clear the stale state.
        assert_eq!(
            ctx.state.lock().unwrap().current_modifiers,
            Modifiers::empty(),
            "stale modifiers must be reconciled away on tap-disable"
        );
    }
}
