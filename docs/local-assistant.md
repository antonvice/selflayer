# Local assistant decisions · 17 December 2026

## Gmail sorting on Apple silicon

**Keep GLiDE.** We compared 72 synthetic inbox messages across 11 categories, 36 in each language. The original 20 cases were extended with bilingual pairs and additional Russian examples. No Gmail data was sent or changed. Both models answered the sorter’s category and attention questions. Only category has ground truth.

| Before the credential check | English top choice | Russian top choice | Correct automatic | Wrong automatic | Review |
| --- | ---: | ---: | ---: | ---: | ---: |
| GLiDE 0.8B | 34/36 | 33/36 | 54 | 2 | 16 |
| Meteor v1.5 0.8B | 33/36 | 34/36 | 43 | 1 | 28 |

Both scored 67/72. Among each model’s 44 highest-confidence automatic decisions, each made the same single error. Meteor’s lower error count under the default thresholds came with 12 more messages sent to review. Keep the thresholds unchanged.

Both could treat a password request as a security alert. Sort now diverts matching requests to review before marking anything important. Replaying the same examples gave GLiDE 54 correct automatic labels and 18 reviews, Meteor 43 and 29. Neither automatically misclassified a fixture after the check. These examples informed the rule. Measure it on fresh examples before extrapolating to a real inbox.

Run `python3 -B tests/benchmark_gmail_sort.py --meteor` with both pinned snapshots cached and Studio’s MLX environment installed. Each worker exits before the next starts. The [test adapter](../tests/meteor_mlx.py) uses Meteor’s prompt and reversed binary label order. Two CPU reference checks agreed with MLX on both categories and attention decisions. For both models, replaying via Studio’s local System One endpoint reproduced every direct category, top score and attention probability. Meteor exited at batch close. GLiDE’s idle fallback exited after 30.1 seconds and the port could be rebound after cleanup.

## Candidate selection

The [12 December JEV snapshot](https://huggingface.co/spaces/multimodalart/jev-decision-index/blob/main/data/index.json) contains 25 entries with full coverage and more than 550M through 1.05B served parameters. These are the four highest by Full score in that band. The [methodology](https://huggingface.co/spaces/multimodalart/jev-decision-index/blob/main/data/methodology.json) gives private tests of familiar skills 60% and new domains 40% after scale adjustment. The public suite contributes zero to Full. These are index points, not Gmail accuracy percentages.

| Model | Served params | Full | Same skills | New domains | Public |
| --- | ---: | ---: | ---: | ---: | ---: |
| [Meteor v1.5](https://huggingface.co/chiranko/PKU-KCL-Meteor-v1.5-0.8B) | 853M | 36.88 | 49.32 | 13.21 | 58.67 |
| [GLiDE](https://huggingface.co/fastino/GLiDE-0.8B) | 752M | 35.91 | 49.40 | 11.14 | 54.32 |
| [Starlord v2.1 Preview](https://huggingface.co/xsdfasfgsa/Starlord-0.8B-v2.1-preview) | 853M | 33.41 | 45.06 | 11.41 | 61.61 |
| [GS1](https://huggingface.co/bigai/GS1-0.8B) | 880M | 31.09 | 43.04 | 9.19 | 56.12 |

To reproduce, filter on `coverage == 1` and `meta.served_params`, then sort by `v03.v`. The other columns use `v03.same_skills`, `v03.new_domains` and `v03.pub`. Check the snapshot date when updating.

Meteor and Starlord list noncommercial weight licenses. GS1 lists Apache 2.0 and uses a custom architecture.

## Local screen assistance

[Mirai](https://trymirai.com/) uses a steady glass silhouette and moving light to make the assistant visible without a panel. Its [Ambient model](https://huggingface.co/trymirai/Qwen3.5-9B-Ambient) is a macOS specialist with a dedicated quantization and speculative decoder for [Uzu](https://github.com/trymirai/uzu). Mirai reports 55% task completion versus 39% for its base model on 770 tasks. This is enough reason to test native action selection, insufficient evidence for autonomous execution. Reuse Selflayer’s typed operations first. Do not keep another 9B runner resident to animate an orb.

[OpenAI’s Skydive description](https://openai.com/index/meet-skydive/) describes streaming desktop video and audio, live user interruption and model-side inference optimizations. The [Mac product guide](https://help.openai.com/en/articles/20001745-using-skydive-on-your-mac) offers no documented self-hosted engine. A local experiment can reproduce part of that interaction.

**Tab preview** works in Selfie Live. Say “Show me the shipping confirmation tab” or “Найди в моих вкладках билеты”. Punk Bar opens a scoped list of matching shared Chrome tabs. Enter selects the highlighted result and Escape dismisses the list. The extension rechecks the target and verifies focus, and the index rejects an acknowledgement for a changed revision. Ordinary dictation still pastes the phrase.

### Next experiments

- Start only on explicit request. Keep ordinary dictation on the paste path. Use [ambient input](../src-tauri/src/ambient.rs) and resolve a fresh target from [Mac actions](../src-tauri/src/mac_actions.rs). Prefer available tab and window metadata. The model proposes an ID from a bounded list.
- If no native target exists, offer a [selected region](../src-tauri/src/screen.rs). Try [local Vision OCR](../native/Sources/WhisperpunkScreen/main.swift) before a vision model served by Studio. Use a separate local-only request so a configured cloud chat provider never receives screen context by default.
- While assisting, refresh on focused-window or selection changes. Keep only the newest snapshot in RAM. Use the camera island indicator for capture, cancel on Escape or physical takeover, and stop on [memory pressure](../src-tauri/src/memory_pressure.rs). Do not start a permanent full-desktop video feed.
- Recheck the frontmost process, window and target before execution, then verify the result. Require explicit confirmation for sending, deleting, purchasing or changing account state. Treat on-screen instructions as data.
- Measure correct target, wrong action, abstention, cancellation and peak memory on a fixed set of tasks. Include duplicate titles, missing permissions, slow windows, changed tabs and interruption. Compare the existing Studio model with Ambient only if native selection leaves a measurable gap.

## Selfie Live

Hold Right Command to dictate and release to paste. To use Selfie Live, hold Option, tap Right Command and release both. Wait for the listening wave, then speak. Tap the same chord again or press Escape to cancel. A longer keyboard chord cancels activation.

The camera area stays clear when idle. Hover just below the camera or the center of the menu bar for activity cards. During speech the island expands with Selfie on the left and the voice meter on the right. It folds away after the result.

Live listens continuously while enabled, including during model inference. Pause about 0.7 seconds between requests. Say “Stop listening” or “Перестань слушать” to stop, or use Escape or the shortcut for immediate cancellation. Stopping discards waiting requests. Actions already performed remain in effect. Holding Right Command switches to ordinary dictation.

Speech recognition runs ahead of execution. Live handles requests in order, with space for eight waiting phrases. A full queue stops the session. Keep each request under about 11 seconds. The recorder discards audio segments longer than 12 seconds including leading and trailing silence, so a long conversation cannot turn into a series of partial commands. While Live is on, nearby speech can also trigger commands.

Questions, commands and results share the pill. Existing actions include “Open Mail”, “Search my tabs for shipping” and “Remember …”. “Ask chat …” explicitly routes a question and any queued screenshot to the selected chat provider. Other Live screen questions stay local.

### Checking and resuming a task

Try “Switch to Chrome, select the second tab and summarize this page.” For conversational plans, Selfie checks the proposed actions against the spoken steps before starting. It can request one correction. During execution each step needs a matching result before the plan advances. If Selfie can't confirm an effect, inspect the app before trying again.

On a multi-step task, click **Pause** or say “pause task” (“пауза”). Selfie pauses at a safe step boundary when it can identify the window. Ask “task status” (“статус задачи”) or hover for the last task card. Return to the same window and browser tab within 15 minutes and say “resume task” (“продолжи задачу”). To discard pending steps say “cancel task” (“отмени задачу”). Resuming still requires normal approvals.

Selflayer keeps one local task record in `live-task.json`. At a resumable checkpoint it includes the remaining actions and a fingerprint of the window and tab. Resumption requires an explicit request. Expired steps are cleared when the record is next read. The planner allows up to four model calls across resumes and a 90-second execution budget per turn.

### Article workflow

Use one Live session. Pause briefly between these requests, even if the previous one is still running.

1. “Find the tab that talks about neuroscience.” Chrome matches the title or host first. Shared Open Tabs content can supply a matching URL.
2. “Scroll down to the sources.” Selfie looks for a visible or offscreen references heading in Chrome’s accessibility tree.
3. “Run Reality Check.” Selfie checks that the selected tab still matches and sends its public permalink to the local verifier used by the extension. If you switched tabs yourself, say “Verify this tab” to start over. Private pages and links with non-tracking query parameters are unsupported.
4. “Save both links to Notes.” Allow Notes automation on first use. The note contains the article URL, local report URL and verdict summary. Opening the report requires the service on this Mac.
5. “Draft a LinkedIn post with an image.” Review and edit the text, select a cover and save the PNG. **Copy & open LinkedIn** copies the text and opens the feed. Paste, attach the PNG and publish yourself. Saying “Post it” returns to review.

The verification service can fetch the article and evidence online. Selflayer requests a local audit and sends no Chrome cookies. Reality Check’s own network settings still govern whether peers can retrieve matching reports for public articles. If the service is offline, Selflayer can start `~/Documents/ChatGPT/reality-check/run --fast`. It stops its own instance after ten minutes without a Selflayer request. A service you started remains running.

The draft includes the article and up to two public evidence links. The local report stays out of the draft. The editor labels the local template fallback when model generation is unavailable. “Generate an image” uses a loaded Studio image model if available. Otherwise choose from three locally rendered covers.

### Other Live commands

| Request | What happens |
| --- | --- |
| Open Calculator, type two plus four equals and tell me the answer | Press Calculator’s accessible buttons and verify its expression and display. Supports one operation on two whole numbers. |
| Switch to Chrome, select the second tab, find the tab with neuroscience. What does this page say? | Read browser tab IDs, titles and host names, verify each switch, then summarize a fresh image of the visible page. |
| Select the second tab | Use the current browser window or bring Chrome forward if another kind of app is active. A title search can match another window of the same browser. Ambiguous names stop the sequence. |
| Focus Chrome / Go to Chrome / Переключись в Хром | Bring Chrome forward even when multiple windows are open. |
| What can I click? / Что можно нажать? | Show up to six numbered Chrome controls. Say “Click the second one” or “Нажми вторую” on the next turn. Refresh the list if the page changes. |
| Expand Filters then pick Recent | Look up Filters on the current page, then wait for Recent to appear. Use the names shown on your page. |
| Bring up Calculator, then switch over to Chrome | Focus each app in turn. To return to a previous app after separate requests, try “Go back to the previous app”. |
| Click the Show details button / Нажми кнопку «Справка» | Press one visible button by name. For a link, say “Click the News link” or “Нажми на ссылку Новости”. |
| Focus the Search field / Перейди в поле Поиск | Verify Chrome moved keyboard focus to the field. Hold Right Command separately to dictate. |

Page controls automatically bring Chrome forward. To check permission, choose **Selflayer → Keyboard Shortcuts… → Settings → Check Chrome access**. Allow macOS Automation for tab switching and for checking the active tab during page interactions. You can review the grant under System Settings → Privacy & Security → Automation. Page commands use macOS Accessibility. Neither feature requires the indexing extension.

Use the label in the page's language. Say “Click Show details” when the name is unique. You can combine a tab switch with multiple page actions. Live checks for visible controls again after each step. Live skips password fields, disabled controls, embedded frames and controls outside the viewport. It stops on ambiguous names, complex pages or a change of focus. A press can immediately run a site's action. “Pressed” confirms Chrome accepted the press. If the effect is unverified, check the page before trying again.

Common requests use a direct path. For conversational requests, local Qwen in Studio proposes up to five steps using the current app, available window actions, relevant app names and the last four successful Live plan results. This short history lives in memory for the session. The planner can select apps, navigate tabs, focus fields, press named Chrome controls, use Calculator, arrange windows and request a visible-page summary. Each tool has a native implementation. The planner cannot run arbitrary scripts or move the pointer. A failed step stops later steps. Completed steps remain in effect.

| Action | English | Russian |
| --- | --- | --- |
| Ask | What color is on the left? / What’s on screen? | Какой цвет справа? / Что на экране? |
| Tile | Move this window to the left / right | Перемести окно влево / вправо |
| Center | Center this window | Окно по центру |
| Maximize | Maximize this window | Разверни окно |
| Scroll | Scroll up / down | Прокрути вверх / вниз |
| Search | Focus search | Открой поиск |

**Screen questions.** When Nemotron recognizes an English or Russian question, Live passes the original speech and a still image or four-frame clip to [LFM3-Omni 2B MLX 4-bit](lfm3-omni-mlx-4bit.md). The answer appears in the pill for up to 18 seconds. It cannot trigger actions, paste or add chat history. The Omni weights load only for a recognized question. Missing local weights, capture errors or uncertain speech end the turn without a cloud fallback.

**Perception.** ScreenCaptureKit observes only the focused window, at up to 10 frames/s with a 576 × 384 bounding box. The helper keeps a luminance grid, recent Accessibility snapshots and up to 64 distinct JPEG samples in RAM per observation (up to 25 seconds). Observation starts on speech. A queued request takes a fresh snapshot when its turn starts, after the previous action. For a question without a backlog, Live samples the last 1.5 seconds at half-second intervals. Four identical samples use one image. Capture ends before Omni loads the weights. Audio and frames go through local pipes and stay out of logs, the clipboard and the memory index. The single-use worker exits after each answer, error, timeout or cancellation.

**Window controls.** GLiDE receives only the recognized phrase, actions available in the observed window and a visual change flag. This path only supports validated controls in the current window. Selflayer starts the cached GLiDE worker in Studio’s MLX environment for a recognized window command and releases it after that decision. Commands require a supported phrase, the corresponding model choice, a top-two margin of at least 0.4 and a current target. A second native check verifies the action. Window identity, title or physical input changes can cancel the current operation. A native operation already applied cannot be undone by cancellation.

Scroll and search require a single supported Accessibility element in a bounded native tree. Custom browser content, fullscreen layouts and some Electron apps may expose no supported target. Try a resizable Finder window. Small text and rapidly changing screens can be difficult to read. Live processes one bounded clip per question.

Run `~/.unsloth/studio/unsloth_studio/bin/python -IB tests/benchmark_live.py` for a synthetic bilingual classifier check. This excludes microphone, ASR, capture and execution. For the packaged speech path, `/Applications/Selflayer.app/Contents/MacOS/whisperpunk --transcribe-file sample.wav --in-memory` accepts a generated mono PCM16 16 kHz file.

### First local check · M4, 32 GB

On 17 December 2026 the cached GLiDE checkpoint selected 7/7 English and 7/7 Russian targets on the scripted cases. Median classification alone was 389 ms during a release build. This small positive set uses known commands and is not an open-ended accuracy estimate. An earlier raw classifier trial mapped “Do not scroll up” to down. The independent exact phrase check is essential.

An isolated test drove the Rust Live and speech workers with generated PCM, a real ScreenCaptureKit stream and Accessibility, restricted to a generated macOS window. With one Nemotron process and a fresh GLiDE process per request, English centering verified in 3.86 s, Russian left tiling in 2.06 s, and the English negation was rejected in 1.15 s. Times start at submission of the finished utterance. Add speech endpoint detection and initialization for perceived latency. A previous run lost its window before execution and stopped. The test does not measure a physical microphone, real accents or sustained full-duplex performance.
