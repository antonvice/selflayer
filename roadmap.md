# Selflayer roadmap

Selflayer is the Mac interface and agent harness. Unsloth Studio is the local model service. The Engine widget controls Studio through its API.

[Bilingual Gmail sorting and local screen assistance](docs/local-assistant.md) now include the GLiDE vs Meteor comparison and voice previews of shared Chrome tabs. Next, evaluate the credential check on fresh examples and test ambiguous tab titles and interruptions before expanding to other windows.

Punk Bar now opens System Settings panes, arranges windows, starts timers and binds command hotkeys. **Copy last dictation** and **Paste here** recover the last eligible take from memory. Harness → Soul controls Selfie’s personality across chat, spoken answers and Hermes.

## Responsibilities

| Owner | Responsibilities |
| --- | --- |
| Selflayer UI | Global shortcuts, microphone capture, launcher, response overlay, draggable widgets, notifications and media previews |
| Selflayer harness | Profiles, conversation history, tools, action validation, workflows, credentials for enabled tools and the local search index |
| Unsloth Studio | Shared model cache and discovery, model switching, memory and prompt caches, speech, embeddings, classification, chat, media generation and fine-tuning |

### Next milestones

1. Recheck cold and warm speech latency, cancellation and model switching on each Studio update. Keep capture and typing responsive while Studio is busy.
2. Verify a complete video and image through the widget once suitable compatible weights are installed. Use direct media embeddings when Studio exposes a compatible API. The installed search already embeds Studio-generated media descriptions.
3. Let scheduled workflows invoke the same typed generation tools as chat. Carry the Studio job ID through cancellation, notification, preview and recovery.
4. Extend project and memory tools in the harness. Keep model lifecycle decisions in Studio and task permissions in Selflayer.

### Studio bridge verification on Apple M4

On November 28, 2026, the signed app transcribed generated English and Russian audio, resolved Calculator without executing the action, and read the tag `LIME-742` from a synthetic screenshot. A 19.5-second recording retained its opening and closing words. Its final Studio transcription request took 145 ms. These are file-based tests of the speech path.

Studio’s EmbeddingGemma 2 F16 GGUF returned 768 dimensions. After taking the same first 256 dimensions used by the index and normalizing them, eight stored text vectors matched at cosine similarity of 0.999948 or higher. Search returned five distinct files after moving the old private encoder out of the active search folder.

A one-step LoRA job used five training examples and one held-out example on the cached Gemma model. Studio reloaded the resulting adapter and answered a test prompt. The Engine widget played a generated stereo WAV. The image and video controls and API contracts were exercised with unavailable model slots and test responses. A successful visual render still requires compatible Studio weights.

### Earlier standalone prototype

The app already supports English and Russian dictation, headset input, optional S1 cleanup, explicit Mac actions, streaming screenshot and voice questions, and incremental file and app search. Its file index uses SQLite, a watcher, multimodal embeddings and LEANN/e-means. It indexes archives by metadata and yields to foreground dictation. The hourly mail workflow reads the existing offline index. Fresh Gmail delivery depends on reconnecting that source. Telegram uses the Hermes gateway.

**First integrated release.** Questions, replies and submitted screenshots now survive closing the window and restarting Selflayer. Search for a word from either side of a conversation with ⌘Space and press Return to resume it. The clock in the same response window opens History. The archive starts with the first question sent on this release. It stores complete turns locally and supplies the selected model with up to five recent question/answer pairs, two images and a bounded text budget. Interrupted questions can be retried explicitly. [Chat controls](docs/getting-started.md#connect-more)

**Models today.** The launcher Engine card and response settings open the hardware profile, local Hugging Face cache and public model catalog. The compact default is the native Unsloth Qwen3.5 4B Q4_K_M package. The managed vision entry checks every unique shard and its processor files. A partial download stays visible with its missing-package status. Hugging Face variants show memory and disk constraints. The two app-managed models now have a **Test** action with an exact-match score, warm time to first text, fixture details and a runtime-specific receipt. With the November 28 Unsloth 4B package the installed app read the screenshot tag and the Russian word. It twice answered 7 for a Python slice whose sum was 11. The latest run took 6.50 seconds for the first screenshot and 0.42–0.54 seconds to first text on warm requests. The earlier 9B run scored 2/3. Broader coding accuracy and estimates for additional models still need evidence. [Mac inference measurements](docs/inference-m4-2026-11-27.md)

**Telegram latency.** Literal arithmetic bypasses inference. Recognized standalone explanations and translations share the installed 4B engine. Contextual and tool requests use the configured Hermes agent. On the M4 a binary-search explanation completed in 7.04 seconds with the runner unloaded and 2.36 seconds median over five warm replies. All twenty isolated arithmetic turns persisted the correct results with zero model calls, a 0.038 s median and a 0.053 s p95. Transport to the phone and broader conversational latency still need measurement. [Prompt accounting and test conditions](docs/fast-turns-and-training.md)

**Quiet windows.** Explicit response actions can raise the overlay. Generic Mac reopen events, duplicate launches and a cancelled picker started from a hidden response leave the desktop alone. The local runtime log records the source of presentations. Use headless checks during foreground work.


**Train today.** Open Train from the menu or Models. Queue the local bilingual voice-intent recipe, set steps and rank, inspect progress, cancel, resume a checkpoint, compare held-out scores, try an adapter and switch back to the base. Jobs survive closing the widget and yield at evaluation and training step boundaries during dictation. Named JSON recipes can now be imported, validated and versioned. Each job keeps the original dataset even after a recipe is edited. The independent MLX package completed an eight-step run. Next work is to collect reviewed examples for ambiguous commands and compare the adapter against its base on them. [Train checks](docs/fast-turns-and-training.md)

**Profiles today.** The response window has Coding, Translation, General and custom profiles. ⌃⌥⌘P cycles without showing a window, and the menu indicates the active profile. Each keeps its model, prompt and five prior configurations. A real 4B run returned different expected code words after a profile change. Projects can now add a scoped instruction to the active profile for that conversation and undo the last edit. A revision check protects a newer correction from a stale editor. Shared tool grants remain on the roadmap.

**Workflows today.** The widget controls the existing indexed-mail heartbeat and event-triggered file-index notifications. It offers manual runs, a 5–180 minute interval, the next check, a recent run history and separate macOS and Telegram delivery statuses. Interrupted reads resume. An unconfirmed Telegram send stays visible for review. The local mail classifier can use the app-managed 4B engine or the existing Studio 9B selection. Eight generated English and Russian messages passed through the 4B workflow with four exact important and four exact routine classifications. The existing account remains offline for fresh Gmail. Its last import is visible in Workflows. The next parity test is a replay of the existing n8n triage workflow with representative branching and retries. [Workflow controller](scripts/workflow_runs.py)

**Projects today.** A project can create or link a local folder, save a brief and tasks, keep its own chat and run an installed test suite. The project is searchable. Its test output and checkpoints survive restarts. A real fixture failed, then passed after a correction, and the local 4B model recalled a task from the reopened project. The next milestone is an agent-proposed patch shown as a reviewable diff, followed by a user-selected verification command. GitHub creation, publication and unattended project editing remain future work. [Project implementation](src-tauri/src/projects.rs)


**Widget behavior.** Keep one black translucent response window for typed input, voice, screenshots and follow-ups. A reply arrives without taking focus. Its buttons, composer and scroll rail are interactive, and the answer body allows clicks through. Carry the same keyboard navigation, short labels, tooltips, reduced motion and accessible names into Settings, Models, Train, Workflows and Projects. An informational widget such as weather can disappear independently of the task that created it. Check each screen-sharing capture mode separately and identify which sharing paths have been verified.

**Index and ownership.** Store each source in one authoritative place. Conversation text, explicit screenshot attachments, project summaries and workflow receipts stay local to Selflayer. Keep indexed mail read-only until the user chooses a separate writing action. Bind connector credentials to their tools. Retrieve only the evidence relevant to the active question. Preserve a source identifier so a user can reopen a result. A closed browser tab expires. A closed conversation window can reopen its saved history. Deleting a conversation must remove its searchable text and attached screenshots.

**Context, corrections and projects.** Assemble the active profile, project instructions, explicit user corrections, selected attachments, relevant index hits, and a bounded tail of turns. Keep a correction's scope visible and treat retrieved text as evidence. A project agent gets a working directory, a task list, a time or token budget and a cancellation control. Checkpoint completed steps before retrying. Persist verified build and test outcomes separately from the plan. Notify the owner when the job finishes or needs a decision.

**Engine lifecycle.** Give dictation first access to recording and keep model loading off the input path. Support low-latency speech previews, warm interactive chat and background embeddings, media generation and training with different memory budgets. Key model caches by revision, format, quantization and companion files. Key reusable prompt caches by model, adapter, engine version, tokenizer and effective prompt. Invalidate a cache when any of these change. Show memory pressure, queue position and residency in Models. Benchmark the independent GGUF and MLX runners against the installed Studio route before selecting defaults. Keep cloud providers selectable for users who choose them.


**Model ratings.** Show fit and task evidence together. Green means the complete model and its companions fit the requested context with headroom and meet a measured task target. Yellow means a measured trade-off or narrow headroom. Red means an identified blocker such as insufficient disk or an unsupported architecture. Use “untested” when evidence is missing. Pair every light with a label for accessibility. Explain the bottleneck, extra download size, and any measured gain from the next larger quantization. Estimate KV cache, image or audio encoders, runtime buffers and training memory separately. Weight size alone cannot predict responsiveness or accuracy.

Save a hardware profile on the Mac and invalidate measurements when the chip, runtime or model revision changes. Hugging Face already exposes hardware compatibility estimates for GGUF and MLX. Selflayer should add the evidence specific to the intended job. For dictation, compare English and Russian word errors, first words and time from release to paste. For screenshots, compare text read correctly and time to first visible answer. For decision models, compare per-action precision, recall and abstentions. Within a task and base revision, recommend the smallest variant that meets the user's speed and quality targets. Mark an estimate and a local measurement distinctly. [Hugging Face hardware compatibility](https://huggingface.co/docs/hub/hardware)


The installed Studio worker selects its MLX training backend on Apple Silicon. It imports the loader and trainer from `unsloth_zoo.mlx`. The Train widget now calls that headless implementation with a local decision recipe. Compare it with native `mlx-lm` using the same train/validation split and adapter settings. Verify a saved adapter reloads in a clean process before presenting it as ready. Some decision models have a classification head and need their own training and export path. [Unsloth's MLX backend](https://github.com/unslothai/unsloth-zoo/tree/main/unsloth_zoo/mlx)

**Tool and workflow ownership.** Let a workflow explicitly select from the same typed tools a chat can use. Keep authentication in native connectors. A triage workflow can check its mailbox cursor every five minutes, classify new messages locally, and produce an alert; writing mail or changing files is a separate action. Studio can run scheduled prompts with selected MCP servers while open. The installed scheduler has a one-hour minimum recurring interval. The existing n8n Gmail workflow also has an event trigger, branching, batching, HTTP and Gmail actions. Migrate one workflow at a time. [Studio scheduler](https://github.com/unslothai/unsloth/blob/main/studio/backend/core/scheduled_tasks/schedule.py) · [n8n Schedule Trigger](https://docs.n8n.io/integrations/builtin/core-nodes/n8n-nodes-base.scheduletrigger/) · [Hermes session heartbeats](https://hermes-agent.nousresearch.com/docs/user-guide/features/heartbeat)

Let the harness draft a workflow as a small versioned JavaScript module. Preview its inputs and actions on a saved fixture before enabling a trigger. A user can ask “replicate my Gmail triage,” inspect the proposed schedule and tools in Workflows, and later change or stop the same job there.


**Small agent harness.** Assemble a system prompt from the active profile, selected tool schemas and bounded retrieved context. Keep user attachments as data. Execute a permitted tool, append its result and continue within a turn and time budget. Persist the session and keep the same conversation when replying to an alert. Hermes already documents this loop. A community example uses a scheduled morning brief followed by an ordinary reply in the same chat. The first implementation should support cancellation, quiet successful checks, deduplication after sleep and explicit approval for effects outside the selected workflow. [Hermes agent loop](https://hermes-agent.nousresearch.com/docs/developer-guide/agent-loop) · [Morning-brief example on Reddit](https://www.reddit.com/r/hermesagent/comments/1u7zayl/can_hermes_wake_up_and_message_me/)

### Verifying the first release

The November 28 build passed 63 JavaScript, 43 Python, 117 Rust and five Swift audio tests. The standard Python suite skipped four environment-specific checks and the Rust suite marked six integration tests optional. Real-model, embedding and headless browser checks ran separately with their required runtimes. Clippy passed with warnings treated as errors. Offscreen browsers exercised Models, Train, Workflows, Projects and Chrome native messaging. The installer verified the original signing identity and preference hashes. The signed app stayed hidden over a full minute of background Hermes and mail traffic. [Timings and test conditions](docs/fast-turns-and-training.md)

On the Apple M4, the local Qwen3.5 9B 4-bit model read `LIME-742` from a test image. After a separate conversation and a database restart, searching those words found the original conversation. A follow-up asked for the backup code. The model returned `VIOLET-319`, which appeared only in the original image. To repeat from the repository root with local Studio running, use the included [two-code image](scripts/fixtures/history-two-codes.png).

```sh
WHISPERPUNK_HISTORY_TEST_IMAGE="$PWD/scripts/fixtures/history-two-codes.png" \
  cargo test --manifest-path src-tauri/Cargo.toml local_vision_reads_the_second_code -- --ignored
```


## The Mac you can operate by voice

The goal is to finish a task from the first word to the last click with your hands off the keyboard. Selflayer should keep you in the app where the work lives. Three intentions cover most of that work.

| Intention | Example | Result |
| --- | --- | --- |
| Write | “Write a reply” followed by a sentence | Words go into the intended field. Copy the last take or paste it again from Punk Bar. |
| Do | “Find the invoices tab” | The Mac changes state. A brief cue identifies what happened. |
| Ask | “Explain this error,” with a selected region | The existing translucent response opens. A follow-up keeps the same context. |

Those are examples of the destination. Today the three paths use distinct shortcuts. Keep that choice for people who prefer a key or work near other speakers.

The first everyday workflows to design for are **dictation** in mail or documents, **navigating** when both hands are busy or using a keyboard is difficult, and **coding or research** across an editor, a browser and the response window. A good end-to-end demo is to dictate an email and recover the last take into an unsent draft.

## Where the app stands

- **Write.** Hold Right Command to dictate into the original field or keyboard-focused editor. Nemotron recognizes English and Russian. S1 cleanup is optional. The pill follows the latest words and tells you when the transcript is available for manual paste.
- **Do.** Hold Option first, then Right Command. A local Needle3 or Intern-Decision model selects supported Mac actions for apps, windows, browser tabs, Finder, sound and brightness. Most commands use English today. “What can I say?” and “Show shortcuts” open the relevant Settings page directly. Those help commands also accept “Покажи команды” and “Покажи сочетания клавиш.”
- **Ask.** Hold Shift + Right Command, type in the response window, or send a screenshot. You can queue an image for the next spoken question. The window streams answers. The chat archive keeps earlier conversations available from History and the launcher. Settings → Shortcuts shows your actual key bindings.
- **Still to build.** Extending hands-free mode and evaluating optional gaze targeting are upcoming work. The current screen capture is explicit. Dictation and actions run locally. AI questions use the provider selected in the response window.

## Voice and accessibility track

| Order | What to build | How to decide it is ready |
| --- | --- | --- |
| 1. Hands-free entry | Opt-in local wake phrase, a short cue when listening starts, silence to end a turn, and spoken pause, resume and cancel. Start with “write,” “do” and “ask” as explicit choices. Keep the existing hold/release path. | Perform ten tasks in each mode without touching a key, covering EN and RU speech. Include pauses mid-sentence, short first words, a cold model, a headset reconnect and a nearby speaker. Run an hour of unrelated conversation and playback with zero unintended pastes or actions. Record misses and false wakes separately. |
| 2. Look to point | Explore gaze selection within Punk Bar. Highlight the candidate and require an explicit confirmation to open the result. Prototype with a mouse and macOS Head Pointer. Trial a compatible eye tracker separately, including calibration, two displays and a way to pause. | Measure pointing on 30 targets. Record time, wrong targets and accidental activations. Enable gaze as an option when it improves selection for a user and looking around alone produces zero clicks. |
| 3. Repeat daily workflows | Add named, inspectable recipes for routines that keep coming up. Start with “prepare a reply” or “explain this error.” Expose each action and its destination. Sending or sharing needs its own explicit instruction. | Complete three real workflows from start to finish. Interrupt each halfway, change focus and resume. A retry must preserve existing work and must never send or apply a completed step twice. |

### Engineering choices

Use the current action helper for execution. Common, unambiguous phrases can take a direct local path, as spoken help does today. Use a small decision model for phrasing that needs interpretation and for choosing among real candidates. Compare Needle3 and Intern-Decision on personal EN/RU utterances, wrong-target rate, refusal rate, and cold/warm time before changing the default. Keep screenshot interpretation in the Ask workflow. A screenshot can inform an answer or a proposed action. The user’s active command supplies authority to act.

For Ask, the first useful profiles are coding help and translation. Each can have its own prompt and the same voice, image and follow-up controls.


### Keep measuring

Track shortcut or wake → retained microphone audio, first useful draft, release → confirmed paste, command → observed OS change, and AI request → first token. Report median and 95th percentile by warm/cold state and input device. Log timing and outcome without transcript or screenshot content. Before making always-listening the default for anyone, measure idle CPU, energy and memory against the existing push-to-talk app on the same Mac. Keep an easy way to pause listening, a visible microphone indicator and a keyboard path through the settings.

The first hands-free milestone is one loop in TextEdit. Wake Selflayer, dictate two sentences, ask it a question, then pause listening. Ship that behind a preference and test it in a real workday before adding camera support.

[Try Selfie Live](docs/selfie-live.md)
