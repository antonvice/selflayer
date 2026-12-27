![Selflayer — One agent harness for your Mac](art/selflayer-banner.svg)

<p align="center">
  <img alt="macOS 14+" src="https://img.shields.io/badge/macOS-14%2B-25263b?style=flat-square&logo=apple">
  <img alt="Apple Silicon" src="https://img.shields.io/badge/Apple_Silicon-M1%2B-6355c6?style=flat-square">
  <img alt="Built with Rust and Swift" src="https://img.shields.io/badge/Rust_%2B_Swift-native-344365?style=flat-square">
  <img alt="English and Russian voice" src="https://img.shields.io/badge/Voice-EN_%2F_RU-12646b?style=flat-square">
  <a href="LICENSE"><img alt="MIT license" src="https://img.shields.io/badge/License-MIT-725198?style=flat-square"></a>
</p>

**Selflayer is a local-first, all-in-one AI agent harness for macOS.** Dictate into any editor, find the tab you forgot about, or teach Selfie a routine and run it by voice.

**[Install](docs/getting-started.md) · [Connect Blazer](docs/providers.md) · [Architecture](docs/components.md) · [Roadmap](roadmap.md)**

[Whisperpunk](https://github.com/antonvice/whisperpunk-dictation) transcribes. [SelfDive](https://github.com/antonvice/selfdive) acts. [Punk Bar](https://github.com/antonvice/punkbar) finds your files, memories and widgets. One app connects all three.

## Try it

| Shortcut | What to do |
| --- | --- |
| Hold **Right ⌘** | Speak. Release to paste into the focused field. |
| Tap **⌥ + Right ⌘** | Start Live. Say “Find the tab about neuroscience”, then “Scroll to the sources”. Tap again to stop. |
| **⌘ Space** | Open Punk Bar. Try `note: Launch on Friday`, `tr: investigate` or `5 km to miles`. **⌘ K** shows actions. |
| **⌘ S** / **⇧⌘ S** | Ask AI about a screen region now or queue it for a question. Add **⌃** for the full display. |

Change shortcuts in the menu bar to avoid conflicts with Spotlight and Save.

## Teach it once

Say **“Learn workflow sunrise”** → **“Open Calculator and type seven plus five equals”** → **“Finish workflow”**. Review the actions, say **“Save workflow”**, then **“Run workflow sunrise”**.

![Selflayer Live workflows with the Research and Sunrise examples](art/live-workflows.png)

![Two individual Mac microphone replays. English took 2.18 seconds and Russian took 2.11 seconds.](art/replay.svg)

*One run per language using Mac voices through the built-in mic. Both brought Calculator forward and changed its display. Timing ends at action confirmation.*

## Inside Selflayer

| | Features |
| --- | --- |
| [Selfie Live](docs/selfie-live.md) | English and Russian dictation, paste recovery, screen Q&A, browser controls, window layouts and four autonomy levels |
| [Punk Bar](docs/punk-bar-raycast.md) | Apps, files, tabs, chats, contacts, calendars, settings, math, units, translation, timers, snippets, clipboard history and hotkeys |
| [Memory](docs/memory.md) | Spoken notes, semantic search, a Markdown vault, linked facts and shared recall through MCP |
| [Harness](docs/getting-started.md#connect-more) | Streaming chat, screenshots, attachments, projects, Hermes, Telegram, personality, tools and skills |
| [Workflows](docs/selfie-live.md#teach-a-live-workflow) | Voice replay, schedules, triggers, run history, Gmail triage and order tracking |
| [Widgets](docs/widgets.md) | Weather, system monitoring and custom dashboards built from prompts and reusable API connections |
| [Engine](docs/providers.md) | [Blazer](https://github.com/antonvice/blazer) by default, Ollama, local OpenAI-compatible APIs and Unsloth Studio for model discovery, hardware fit, training and media |

**Speech** uses native Nemotron or a configured local server. Blazer transcription is planned.

**Live starts read-only.** Review permissions and the selected AI provider before sharing screen content or files. [Privacy and setup](docs/getting-started.md#permissions) · [MIT](LICENSE) · [Notices](NOTICE.md)
