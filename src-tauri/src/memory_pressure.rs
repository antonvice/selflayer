//! macOS asks us to shed idle chat weights. There is no pressure polling timer.
use block2::RcBlock;
use dispatch2::{
    _dispatch_source_type_memorypressure, dispatch_source_memorypressure_flags_t as Pressure,
    DispatchObject, DispatchRetained, DispatchSource,
};
use objc2_foundation::{NSProcessInfo, NSProcessInfoThermalState};
use std::sync::atomic::{AtomicBool, Ordering};
use tauri::{AppHandle, Manager};

pub struct Monitor {
    source: DispatchRetained<DispatchSource>,
    limited: AtomicBool,
}

impl Monitor {
    fn listen(
        source: DispatchRetained<DispatchSource>,
        callback: impl Fn() + Send + Sync + 'static,
    ) -> Self {
        let block = RcBlock::new(callback);
        // Dispatch copies the callback and owns it through cancellation.
        unsafe {
            source.set_event_handler_with_block(RcBlock::as_ptr(&block));
        }
        Self {
            source,
            limited: AtomicBool::new(false),
        }
    }

    pub fn cancel(&self) {
        self.source.cancel();
    }
}

const WARNING: usize = (Pressure::DISPATCH_MEMORYPRESSURE_WARN.0
    | Pressure::DISPATCH_MEMORYPRESSURE_CRITICAL.0) as usize;
const NORMAL: usize = Pressure::DISPATCH_MEMORYPRESSURE_NORMAL.0 as usize;

fn reason(memory: bool, thermal: NSProcessInfoThermalState) -> Option<&'static str> {
    if memory {
        Some("Memory pressure")
    } else if matches!(
        thermal,
        NSProcessInfoThermalState::Serious | NSProcessInfoThermalState::Critical
    ) {
        Some("High thermal pressure")
    } else {
        None
    }
}

pub fn background_limit(app: &AppHandle) -> Option<&'static str> {
    let memory = app
        .try_state::<Monitor>()
        .is_some_and(|m| m.limited.load(Ordering::Relaxed));
    reason(memory, NSProcessInfo::processInfo().thermalState())
}

pub fn start(app: &AppHandle) {
    // This dispatch source takes no file descriptor and uses the default queue.
    let source = unsafe {
        DispatchSource::new(
            std::ptr::addr_of!(_dispatch_source_type_memorypressure).cast_mut(),
            0,
            WARNING | NORMAL,
            None,
        )
    };
    let handle = app.clone();
    app.manage(Monitor::listen(source, move || {
        let monitor = handle.state::<Monitor>();
        let flags = monitor.source.data();
        // Clear on recovery, including a recovery coalesced with an older warning.
        let limited = flags & WARNING != 0 && flags & NORMAL == 0;
        monitor.limited.store(limited, Ordering::Relaxed);
        if limited {
            crate::diagnostic(&handle, "Memory pressure: deferring background model requests");
        }
    }));
    app.state::<Monitor>().source.activate();
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn dispatch_delivers_and_cancels_without_pressuring_the_machine() {
        let (send, receive) = std::sync::mpsc::channel();
        // Exercise the identical event-handler registration with a process-local data event.
        let source = unsafe {
            DispatchSource::new(
                std::ptr::addr_of!(dispatch2::_dispatch_source_type_data_add).cast_mut(),
                0,
                0,
                None,
            )
        };
        let monitor = Monitor::listen(source, move || {
            let _ = send.send(());
        });
        monitor.source.activate();
        monitor.source.merge_data(1);
        receive
            .recv_timeout(std::time::Duration::from_secs(3))
            .unwrap();
        monitor.cancel();
    }
    #[test]
    fn voluntary_background_work_yields_only_to_elevated_pressure() {
        use NSProcessInfoThermalState as Heat;
        for state in [Heat::Nominal, Heat::Fair] {
            assert_eq!(reason(false, state), None);
        }
        for state in [Heat::Serious, Heat::Critical] {
            assert_eq!(reason(false, state), Some("High thermal pressure"));
        }
        assert_eq!(reason(true, Heat::Nominal), Some("Memory pressure"));
    }
}
