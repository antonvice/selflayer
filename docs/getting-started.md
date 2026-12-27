# Get started with Selflayer

Selflayer is a developer preview for Apple Silicon Macs running macOS 14 or newer. Build from source with Xcode (Swift 6.2+), current stable Rust and Cargo, Node.js and npm, and Python 3.11+. Model weights and account credentials are separate.

## Build

```sh
git clone https://github.com/antonvice/selflayer.git
cd selflayer
npm ci
npm run build:mac -- --ad-hoc
open src-tauri/target/release/bundle/macos
```

Copy **Selflayer.app** to Applications. Quit an existing copy before replacing it. For regular development, use [persistent signing](macos-signing.md) and run `npm run build:mac` without `--ad-hoc` so rebuilds keep the same signing identity.

## Models

**For dictation** you can run the native Nemotron 3.5 speech runner. From the checkout, install the pinned speech weights and accompanying S1-mini cleanup assets into the local model directory.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install huggingface_hub
.venv/bin/python scripts/setup-models.py
```

**For chat and Live planning** [start Blazer or choose another local server](providers.md). The [three components](components.md) ship together.

**For Studio features** start [Unsloth Studio](https://unsloth.ai/) Desktop and enable its local API on `127.0.0.1:8888`. With Selflayer in Applications, run the following from the checkout.

```sh
./scripts/Setup\ Models.command --voice
```

This creates a local inference credential and enables switching among installed models in Studio. It disables automatic model downloads. Install a chat model through **Engine** or Studio. Choose a vision-capable model for screenshots. Studio can also serve speech when the native weights are missing. Some actions use GLiDE 0.8B in Studio’s MLX environment. Available training and media tasks depend on the Studio version, models and hardware.

## Permissions

Open Selflayer from Applications and use the menu bar to check **Keyboard Shortcuts** and **Settings**. In **System Settings → Privacy & Security**, grant access as needed.

| Access | Used for |
| --- | --- |
| Microphone | Dictation and Selfie Live |
| Accessibility and, if requested, Input Monitoring | Global shortcuts, focused text delivery and app controls |
| Screen Recording | Screenshots and questions about the screen |
| Automation | Controlling browsers and other apps |
| Contacts, Calendars, Location, Files and Folders | Search results, local weather and file indexing |
| Notifications | Timers and enabled workflow alerts |

Review **⌘Space** and **⌘S** before starting. They can compete with Spotlight and Save. For a first test, hold Right Command in a blank TextEdit document, speak, then release. If delivery fails, search for **Copy last dictation** in Punk Bar.

Live starts in **Read only**. Navigation can still change the focused app or tab. During learning, demonstrated actions run immediately. Editing a saved workflow does not run it. See [autonomy levels](selfie-live.md#choosing-permissions).

## Connect more

- **Search** · Run `./scripts/Setup\ Models.command --search` to provision the local search environment. Indexing covers accessible files in the home folder and iCloud Drive. Audio and video decoding use FFmpeg and FFprobe. For tab search, use **Connect Chrome** in Settings, load the unpacked extension and grant site access selectively.
- **Chat** · **⌃⌥⌘ Space** shows or hides the conversation. **⌃⌥⌘ N** starts a new one. In Punk Bar, press **⇧⌥⌘ Return** to attach a selected file or tab. Use **Harness** for personality, tools and skills.
- **Memory** · Use `note:` to save and `memory:` to recall. See the [shared vault and MCP setup](memory.md) for other agents.
- **Workflows** · Start with **Live workflows → Use example**. Review mail permissions and preview the proposed changes before enabling Gmail actions. [Widgets](widgets.md) can use external APIs you approve.
- **Translation** · With uv available, run `python3 scripts/translation.py --install` for offline English and Russian translation.

The app retains the original bundle identifier `com.antonvice.murmur` and internal `whisperpunk` names for compatibility. Local application data can include transcripts, chats, indexed text and workflow arguments. Keep it out of public repositories. Hosted AI providers receive submitted prompts and attachments. Integrations such as Gmail, Telegram and weather contact their respective services.

## Development checks

After building native helpers, run `npm test` for JavaScript, Python and Rust, and `swift test --package-path native` for capture tests. Some integrations require optional local dependencies. A build does not verify microphone access, model availability or account connections.
