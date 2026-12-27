# Punk Bar and Raycast on macOS

This comparison covers Raycast's documented Root Search and built-in Mac command families as of December 6, 2026. Store extensions are an open-ended catalog. The table covers how they surface in the launcher. [Raycast Search Bar](https://manual.raycast.com/search-bar), [Raycast Manual](https://manual.raycast.com/), [Raycast FAQ](https://www.raycast.com/faq)

| Area | Raycast | Selflayer |
| --- | --- | --- |
| Launcher home and search | Compact mode, favorites, recent files, configurable ranking sensitivity and learning from repeated selections | Four home widgets, saved favorites and a Recent items view. Explicit aliases and repeated selection influence ranking. |
| Apps and files | App aliases, app keywords, indexed filenames and folders, optional Spotlight content search, file metadata, folder navigation and file actions | Installed apps, custom and built-in aliases, a Files scope, previews, Finder reveal and multi-attach |
| People | Apple Contacts search, details, copy, open card and contact creation | Local name and nickname search, including transliteration and `Contacts:` scoping. Return opens the Apple Contacts card. Messages and Contacts also launch by app name |
| Inline calculator | Math, units, currency and crypto, dates, time zones, color conversions, percentages and history | Local arithmetic, unit conversions and history. Copying a calculation saves it in history. |
| Actions | Contextual ⌘K menu, primary and secondary actions, aliases, per-command hotkeys, command inputs, deep links and ranking reset | ⌘K opens actions for the selected result. Return opens or copies, and the Finder and attachment shortcuts still work. |
| URLs and quicklinks | URL recognition, bookmark-like links to URLs, paths and apps, parameterized links, import and export | Open browser tabs and resume chats or projects by search. `Gmail:` searches mail and `Gmail:inbox:` limits live search to the inbox. Open pasted web URLs, browse open Chrome tabs and save links to URLs and paths. Quicklinks can prompt for a search term. |
| Calendar and focus | Today's events in Root Search, calendar commands, focus sessions, timers and menu-bar controls | Gmail triage can file supported invitations in Calendar and save bill reminders after macOS grants. Calendar search covers the next 30 days using Apple Calendar. Focus commands are open. |
| Clipboard and reusable text | Clipboard history, snippets including expansion, dynamic placeholders, emoji and symbols | Opt-in local text history with a cap and expiry. Named snippets support date and time placeholders. Emoji search is open. |
| Notes and translation | Raycast Notes and translator, with optional sync | Searchable local notes, chats, project notes and a translation profile. A dedicated translator command is open. |
| OS and window controls | System Settings panes, system commands, window layouts, window navigation, Hyper Key, Auto Quit and Run | Built-in Mac voice actions, app and window switching, screenshots, launcher hotkey and shortcut sheet. Settings panes and four window layouts are searchable. Hyper Key remains open |
| AI and input | Quick AI, chat, screenshots, screen awareness and dictation, AI commands and tools, agents, projects, skills, model and provider settings | Typed, voice and screenshot questions, dictation, searchable local chats and open tabs, attachments, profiles, projects, Studio engines and model management |
| Workflows and extensibility | Store extensions, script commands, AI tools, Browser Extension, MCP, scheduled Automations, extension development tools | Built-in scheduled and event workflows, editable bounded recipes, mail alerts and Gmail triage. Four registered tools are shared across launcher, voice actions and workflow nodes. A general extension API and arbitrary workflow imports are open. |
| Personalization and extra tools | Themes, cloud sync, settings import and export, games, iOS widgets and shortcuts, team sharing and admin controls | Local macOS surfaces and preferences. Cross-device sync, team administration and games are outside current Punk Bar scope |

[Search Bar and result types](https://manual.raycast.com/search-bar) · [Action Panel](https://manual.raycast.com/action-panel) · [Calculator](https://manual.raycast.com/calculator) · [File Search](https://manual.raycast.com/file-search) · [Quicklinks](https://www.raycast.com/core-features/quicklinks) · [AI and plan features](https://www.raycast.com/pricing)

## Use Punk Bar

- Press **⌘K** on a result to see its available actions. From the home screen, use the same menu to create quicklinks and snippets or open a search scope.
- Use **Add favorite** to put a result below the home widgets. Use **Set alias** to give it a short direct search term. Repeated selections promote equally matching results.
- Type `Workflows:` for scheduled and manual recipes, mail heartbeat, Gmail triage and index alerts. Each result shows its last recorded outcome and next run or trigger. Choose **Run now** in Actions where available.
- Type `Clipboard:` and open Actions to set 1-, 7- or 30-day retention. Capture is off by default. It stores up to 250 recent plain-text entries locally, skips pasteboard entries marked concealed or transient, and clears stored history when turned off.
- Type `Calendar:` for events in the next 30 days, or enter `5 km to miles` directly. Calendar search requires the macOS Calendar grant.
- Type `Tools:` to see the installed command phrases. The same arguments work in a voice action and when drafting a workflow. For example, type or say `convert 5 km to miles`, or ask the workflow editor to convert that distance when the workflow runs.

## More launcher commands

- Open **UI** for the Selflayer Guide. Search by topic, choose a card to read it, and use **All topics** to return. **Shortcuts** groups the current bindings by task.
- Use `Recent:` for previously opened results. `Files:` isolates the local file index and `Tabs:` browses the open tabs shared by the Chrome extension. In Voice Actions, “Search my tabs for invoices” or “Покажи вкладку доставка” previews matches. Press Enter to switch.
- Paste a web address to open it. In a saved quicklink, `https://example.com/search?q={query}` asks for a search term when opened and encodes it for the URL.
- Copy an arithmetic or conversion result with Return to save it under `Calculations:`. ⌘K can reload the expression or remove a saved result.
- Use `Notes:` and ⌘K → **New note**. Search the title or text, then press Return to reopen the editor. Snippets expand `{{date}}`, `{{time}}`, and `{{datetime}}` when copied. **Copy raw snippet** copies the template.

## Desktop commands

- Search for Wi-Fi, Bluetooth or Sound, or browse **Settings:**. **Layouts:** offers left half, right half, center and maximize on the active window’s display.
- Enter **timer 10m**, **45 seconds** or **1h**. Open **Timers:** to see finish times and cancel a running timer. macOS delivers the notification even if you quit Selflayer.
- Select a desktop command, registered tool or widget and use **⌘K → Assign global hotkey**. Enter a chord such as `ctrl+option+l`. Use **Hotkeys:** to change or remove assignments.
- Search for **Copy last dictation** or **Paste here** to recover the most recent completed take. Selflayer keeps one take in RAM until it quits. Clipboard history can stay off.

## Next launcher milestones

1. Add emoji and symbol search, richer calculator conversions, and a direct translation command.
2. Add a local export/import format for launcher items. Evaluate extension compatibility after the native actions are stable.

## Gmail cutover

Hourly **Sort** checks unread inbox mail and only adds labels. It skips already processed messages. No notifications, replies, drafts or moves. The first eligible message starts a local GLiDE 0.8B worker through Studio’s saved System One connection on loopback port 8765. Only cases routed to Needs Review get a second pass through the local Nemotron Decision 8B MLX worker. The same confidence thresholds and credential checks apply again. An unavailable second pass leaves the Needs Review label. Both processes exit at batch end and have 30-second idle timeouts. A missing GLiDE checkpoint, changed connection or occupied port leaves mail untouched for retry. The worker requires Studio’s MLX environment and the pinned Fastino snapshot named in `scripts/glide_mlx.py`.

Sort sends suspected requests for passwords or verification codes classified as security alerts to review. To repeat the [English/Russian comparison](local-assistant.md) with cached GLiDE and Meteor weights, run `python3 -B tests/benchmark_gmail_sort.py --meteor`. It uses 72 synthetic messages without Gmail or a running Studio server. Omit `--meteor` for the older Laya comparison with Studio open.

Open Workflows → Gmail triage. Test sample runs a generated receipt through the local GLiDE connection and writes a run receipt. Connect Gmail asks Google for a separate Gmail management grant, then starts from a current history cursor. Preview is the default. Future messages get a category receipt in Selflayer. Apply mode can label mail, move spam and scams, create reminders and supported calendar entries, and prepare recruiter drafts. Send mode can send the same fixed reply with its selected résumé. The mode applies to future triage runs.

Reply files opens the private folder for `reply.txt`, `infrastructure.pdf`, and `applied_ai.pdf`. Mac access requests Calendar and Reminders consent. A Gmail thread with a prior sent message or draft is ineligible for a recruiter reply. Unconfirmed reply attempts require checking Gmail before following up. Gmail triage works independently of the indexed-mail heartbeat, whose read-only Gmail importer needs its own consent. [Gmail history sync](https://developers.google.com/workspace/gmail/api/guides/sync)
