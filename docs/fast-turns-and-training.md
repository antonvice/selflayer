# Telegram latency and local training on the M4

Measured November 27–28, 2026, on an Apple M4 with 32 GiB unified memory. The Telegram numbers below distinguish a saved production turn from tests in a disposable profile. The tests ran offscreen.

## Where the 16,474 input tokens went

The saved question was `what is 6x7`. Hermes recorded one Qwen3.5-9B-4bit call, 100 output tokens and zero tool calls. The provider call took 353.4 seconds. The gateway reached its send step 361.9 seconds after receipt. The saved answer contained 42. The gateway record does not establish when the phone displayed it.

| Reconstructed input | Qwen tokens |
| --- | ---: |
| System message | 7,878 |
| 21 tool definitions and their chat-template syntax | 8,296 |
| User question | 6 |
| Remaining message framing | 17 |
| Total reconstructed with the installed tokenizer | 16,197 |
| Additional tokens in the provider’s recorded count, unexplained | 277 |

The persona file accounts for 4,347 system tokens. Counting individual sections gives roughly 1,676 for execution guidance and 1,659 for skill descriptions. Section boundaries affect tokenization. The advertised tools covered files, terminal, browsing, delegation, skills and LEANN memory. The session had a single user turn. Raw private instructions and messages stay in the local database. [Count-only reporting script](../scripts/hermes-prompt-report.py)

## What takes the short route

Whisperpunk’s plugin uses Hermes’s normal Telegram turn and persistence hooks. It handles bounded literal arithmetic locally and can answer standalone explanations, quoted translations and qualifying `quick:` questions using a compact prompt. Attachments, contextual questions, explicit tool requirements and ambiguous turns keep the configured agent. Local Studio can warm the selected model when the first provider request needs it. Disable the optional integration with `hermes plugins disable whisperpunk-fast`. [Plugin](../integrations/hermes/whisperpunk-fast/__init__.py) · [Hermes plugin guide](https://hermes-agent.nousresearch.com/docs/developer-guide/plugins)

| Disposable Telegram-profile run | First visible text | Complete | Provider use |
| --- | ---: | ---: | --- |
| Literal arithmetic | Complete answer | 0.88 s | Zero main-turn calls, exact 42 saved |
| Explain binary search in one sentence, cold | 33.20 s | 39.03 s | Real local Qwen. 38 input tokens, 34 output |
| Same explanation, warm | 2.25 s | 8.59 s | Real local Qwen, one short request |
| Read a marker from a file | Complete answer | 0.24 s | Controlled model choices, real Hermes file tool and persisted marker |

A separate run exercised twenty fresh sessions in the installed Hermes turn loop, varying the literal expression each time. All twenty answers were correct and persisted. Median completion was 0.053 s, p95 was 0.10 s and the first cold turn took 1.76 s. The model received zero calls. The live gateway reloaded the plugin over its control socket. These measurements exclude Telegram transport and phone display time. `--arithmetic-samples 20` repeats this test locally. The arithmetic improvement comes from bypassing inference. The cold explanation still pays for startup, and longer answers still pay per generated token. Run `scripts/check-hermes-fast.py --live` with the Hermes interpreter to repeat the exercise without sending anything to Telegram. [Harness](../scripts/check-hermes-fast.py)

### The 4B path in the installed app

The published tool schemas and long persona are useful when the agent needs to act. A private local socket lets the same Hermes turn call Whisperpunk’s 4B engine directly for a recognized standalone question. The plugin stores the reply in the ordinary Hermes session. Explicit file requests still pass through the full tool loop. A busy foreground gets priority. A missing or disabled bridge allows the configured local Hermes provider to handle the compact prompt. The desktop model selection stays independent. [Routing](../integrations/hermes/whisperpunk-fast/__init__.py) · [App bridge](../src-tauri/src/chat/compact.rs)

With the first 4B prompt the model used 42 output tokens for a single-sentence explanation. One cold reply took 23.95 s and five warm replies had a 5.63 s median. Asking for a precise explanation in at most twenty words produced the correct binary-search explanation in 17 tokens. On the final signed build the six end-to-end Hermes runs used 50 input and 17 output tokens each. The first finished in **7.04 s** with the runner initially unloaded. The next five took 2.14, 1.79, 2.36, 2.72 and 2.54 s, with a **2.36 s median**. These are complete replies produced inside the gateway harness. Machine load and OS file caches affect cold timings.

The same run verified twenty new arithmetic sessions with a 0.038 s median, a 0.053 s p95, a 0.97 s first turn and zero model calls. The fixture for a tool question exercised the real Hermes file reader with controlled model selections. All 27 sessions persisted their expected answers. To reproduce locally with the installed Hermes interpreter and Whisperpunk running, use `scripts/check-hermes-fast.py --app-bridge --direct-samples 6 --arithmetic-samples 20`. No Telegram network request is part of this fixture.

A separate run first supplied an earlier tool call and its private synthetic marker. `quick: Explain binary search in one sentence` sent just the new question to the 4B bridge. Hermes saved the answer and recorded the same 50 input and 17 output tokens. It finished in 10.15 s. `--after-tool` reproduces this case. References to the previous result or an attached screenshot continue to use the ordinary agent. [Plugin installer](../scripts/setup-hermes.py)

The optional `--real-tool` check asks the configured Studio 9B model to choose a tool and read a generated local file. On the first run Studio reported that the GPU stopped responding and unloaded its worker. On a second run the normal warm-up completed, but the test reached its 150-second total budget before it received the marker. The controlled fixture above verifies Hermes file dispatch and persistence. Model-selected file access through Studio still needs a successful end-to-end run. The recorded GPU failure occurred hours after the original arithmetic question, so the cause of the throttling during that question remains unknown.

## Whisperpunk’s local engine and Train

**Managed MLX** now calls MLX-VLM directly, reads the pinned Hugging Face snapshot and keeps one worker per active application. Its offscreen two-turn test read `LIME-742`, then recovered `VIOLET-319` from the original screenshot on a text-only follow-up. The worker reported one load. The Studio HTTP provider remains available for Hermes and for anyone who selects it. The first test used Studio’s Python packages. A subsequent three-turn check ran in Whisperpunk’s independent environment and verified reuse on the same screenshot and replacement on a different one. Its 74 pinned packages passed `uv pip check`. The installed environment occupied 777 MiB and reused the shared weights. Models can install it through **Set up MLX…**. [Installer](../scripts/setup-mlx.py) · [Exact package versions](../scripts/recipes/requirements-mlx-mac.txt) [Worker](../scripts/unsloth_worker.py) · [Real-model test](../tests/test_mlx_worker.py)

**Train** sends language-model training jobs to Studio. Test decision model uses the same local GLiDE 0.8B as voice commands. Older decision adapters are archived and are incompatible with GLiDE.

Whisperpunk's **4B llama.cpp** backend installs the 16,889,708-byte upstream Apple Silicon archive after checking its SHA-256. The installed headless subset occupies 31 MiB on this Mac. It reads the 2,648,593,216-byte Q4_K_M blob and 675,569,120-byte visual projector from their shared cache. Both a native app screenshot request and a warm follow-up returned the exact codes in the fixture. In the two-turn test, startup took 5.04 s, the first image reply took another 4.19 s, and the follow-up streamed in 0.49 s and finished in 1.01 s. In a separate cold app invocation, a single screenshot took 20.88 s. Closing the last lease stopped the local server. These measurements cover small generated fixtures. [Pinned upstream release](https://github.com/ggml-org/llama.cpp/releases/tag/b12776) · [Native engine](../src-tauri/src/gguf.rs)

The MLX worker now caches the visual features for the last screenshot while its model is warm. A three-turn run returned the two different codes on one image, then read a new code on another image with the same dimensions. The second turn reused the features. The third computed new ones. [Vision regression](../tests/test_mlx_worker.py)

The file attachment regression scanned two documents containing different build tags, removed one staged document and asked the native local 9B model for the tag. It returned `FERN-583` from the retained file. Search selection, exclusion and single focus also passed in the headless launcher. [Native integration tests](../src-tauri/src/chat.rs)

## Measuring models in the app

Models → **Test** runs the same generated inputs through the native chat engines. A new CLI process starts with unloaded weights; interactive rechecks can reuse an already loaded model. The two text tasks follow the screenshot on the same engine. Their first-text values measure time from submission to the first nonempty response chunk.

| Engine on this M4 | Exact matches | First screenshot complete | Python first text / complete | Russian first text / complete |
| --- | ---: | ---: | ---: | ---: |
| Qwen3.5 4B Q4_K_M, upstream llama.cpp | 3/3 | 9.04 s | 0.78 / 1.23 s | 0.86 / 1.11 s |
| Qwen3.5 9B 4-bit, standalone MLX-VLM | 2/3 | 23.78 s | 1.37 / 1.72 s | 1.82 / 2.33 s |

A second pass through the installed app scored 3/3 and 2/3 again. The 4B screenshot completed in 10.29 s and its warm responses began in 0.42 and 0.67 s. The 9B screenshot took 16.85 s and the warm responses began in 1.28 and 1.61 s. The 9B returned `13` for the Python question whose answer was `11`. Three small checks establish suitability only for those inputs. The picker reports a green result when all three match, both warm answers begin within two seconds, and both finish within five. Recheck after a hardware, runner, fixture or model revision change. Saved receipts contain the generated answers and timings. A broader coding, translation and vision comparison remains open. [Native benchmark](../src-tauri/src/chat/benchmark.rs)

## Profiles, open tabs and quiet windows

Coding, Translation, General and user-created profiles save their own model and prompt. A headless native test asked the 4B model the same question with two saved profiles and received their distinct expected answers, `PINE` and `JADE`. Migration, restart, stale edits and undo have separate regression coverage. [Profile implementation and tests](../src-tauri/src/chat/profiles.rs)

A disposable headless Chromium profile exercised native messaging, text and URL redaction, a denied origin, dynamic edits and removal after navigation and close. A separate real EmbeddingGemma check found a generated algorithm page by paraphrase, then verified its removal. Personal Chrome access starts with Settings → General → Connect Chrome and a site grant in the extension. [Chrome integration](../integrations/chrome-tabs)

The signed app stayed hidden during a background macOS reopen and a duplicate executable launch. Across eleven observations Whisperpunk never became frontmost, displayed a panel or logged a response presentation. Native diagnostics now record the source of each response presentation, and preview processes write to their own runtime directory. Historical logs cannot identify what presented the overlay during the original incident.

With the installed app hidden, `swift scripts/check-hidden-mac.swift --seconds 20 --reopen` checks window metadata, frontmost state and new presentation log entries. It issues a background reopen and a duplicate launch. Omit `--reopen` to observe without launching anything. [Offscreen regression](../scripts/check-hidden-mac.swift)

The final signed installation stayed hidden across **233 observations over 60 seconds**, including 24 Hermes fixture turns, eight local mail classifications, a background reopen and a duplicate launch. The model work completed in 35.1 seconds. Whisperpunk never became frontmost, displayed a panel or logged a response presentation. All three standalone explanation turns followed a previous tool exchange. They took 8.99, 2.20 and 2.47 s. The twenty arithmetic sessions had a 0.039 s median and 0.058 s p95. The app and the gateway used the same packaged plugin files.

## Workflows, project checks and memory

The Workflows widget ran against a disposable mail index. A synthetic new message produced a manual run receipt and a simulated accepted Mac delivery. The installed 4B engine then classified eight generated English and Russian messages through the real scheduler, selecting all four important messages and skipping all four routine ones. The four two-message batches took 8.95, 3.76, 1.92 and 5.18 s. The workflow saved its cursor, counts and local outbox entries. Separate tests cover pressure deferrals, retry, sleep, queued and uncertain Telegram deliveries, and recovery after a crash. The real mail source was left offline and its existing engine choice was preserved. The widget reads the importer's timestamp even when a stale marker is copied today. [Synthetic end-to-end mail check](../scripts/check-mail-engine.py)

The Projects widget passed an offscreen 360-pixel test covering workspace creation, a scoped instruction edit and undo, task completion, an unsaved brief during a check, failed and passed checks, cancellation, restart and opening the linked chat. The native runner independently executed a real failing Python test and its corrected version. Both outputs were saved in the project database. After reopening a project, the 4B engine answered `MAPLE-734` from its saved task. It then answered `CEDAR-812` from the new project instructions. Other conversations kept their own prompts. The runner’s deadline and parent disconnect tests verified cleanup of child processes. [Projects](../src-tauri/src/projects.rs) · [Runner](../scripts/project_check.py)

The Models widget displayed both real scorecards at 360 pixels and preserved the selection after its **Unload** action. A separate process test exercised MLX release and restart. After the last 4B Telegram fixture reply, the installed app's owned llama.cpp process exited after 119.9 s with a different desktop provider selected. The native dispatch subscription was exercised with a process-local event. Tests covered nominal, fair, serious and critical thermal states and local-engine deferral. No system-wide memory or thermal pressure was induced. Historical data cannot establish whether the original slowdown included thermal throttling.
