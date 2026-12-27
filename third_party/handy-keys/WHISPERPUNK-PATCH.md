Vendored handy-keys 0.3.4 from crates.io. Preserve these local changes when updating:

- Non-blocking macOS listeners use `CGEventTapOptions::ListenOnly`; blocking callers retain `Default`. Observation cannot swallow OS input during permission changes.
- Registered blocking shortcuts use the HID tap when available and consume their key through repeats and release, even if the modifier is released first. A plain Space remains available to the focused application.
- macOS modifier state comes from post-event flags, including Apple's device-dependent side masks, rather than toggling on every notification. Duplicate releases, both Command keys, and Fn are handled. Repaired/tap-disabled releases are sent to the manager so its pressed set also recovers.
- Paste events tagged `0x57504B50` by Whisperpunk's native helper are ignored before modifier reconciliation. Other applications' synthetic events remain observable.
- Modifier-only holds emit `HotkeyState::Cancelled` when another key/mouse button makes a normal chord (for example Command+Delete). They rearm after modifier release. Keyed shortcuts retain their behavior; the example handles the additional state.
- Hotkey events carry a skipped-in-serialization `Instant`, allowing stale activation detection. `try_recv_result` distinguishes a disconnected listener from an empty queue, while `try_recv` remains compatible.
- Unregister removes pressed/cancelled state. Regression tests cover repeated chords, missed releases, side-specific flags, own synthetic paste, and Fn without posting keyboard events.
