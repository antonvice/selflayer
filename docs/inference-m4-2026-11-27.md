# Choosing Whisperpunk's Mac inference engines

The test machine is an Apple M4 with 10 CPU cores, 10 GPU cores and 32 GiB of unified memory, running macOS 26.6.2. Model setup now reads the chip, core counts, architecture, macOS and memory from the OS and saves them locally in `model-hardware.json`. The first release target is one Mac app with optional headless engines. Whisperpunk can read an existing model in place, start its runner on demand and keep using the same capture, search and response windows. [Hardware probe](../scripts/model-hardware.py)

## Chat and screenshot tests

| Runner and artifact | Warm first visible text | Warm decode | Screenshot result |
| --- | ---: | ---: | --- |
| Upstream llama.cpp b12776, Qwen3.5 4B Q4_K_M | 0.39 s | 7.8 tokens/s | LIME-742 |
| Unsloth llama.cpp b12776-mix-ef2df21, same GGUF | 0.37 s | 8.3 tokens/s | LIME-742 |
| Direct MLX-VLM, Qwen3.5 9B affine 4-bit | 1.66 s | 7.2 tokens/s | LIME-742 |
| Unsloth Studio HTTP API, same MLX snapshot | 1.75 s | 6.6 tokens/s | LIME-742 |

Each runner handled the same synthetic Python question, a generated screenshot containing a build tag, and three deterministic number sequences. All five answers matched exactly for each runner. Warm values are medians of the three text sequences. The token rate uses completion tokens after the first visible chunk. These are short serial trials on an in-use Mac. Coding accuracy, long-context memory, and the relative quality of quantizations need separate evaluation.

The November 27 runs predate the switch to the pinned Unsloth Hugging Face package on November 28. The two earlier 4B runs used the identical 2.65 GB GGUF and 0.68 GB vision projector already in Ollama storage. The two 9B runs used the identical 5.95 GB, group-size-64 MLX snapshot. These are controlled runner comparisons within each pair. The 4B and 9B pairs have different parameter counts and formats. The different first-load timings also include imports, loading and filesystem cache effects. [Reproducible chat and vision benchmark](../scripts/benchmark-mac-inference.py)

The signed app also read `LIME-742` through its own screenshot preprocessing, normal system prompt, and Studio connector. On the final installed build the first visible response chunk arrived in 7.19 seconds and the full answer in 8.04 seconds. This was one synthetic screenshot on the in-use Mac. It is a separate application-level measurement from the warm text-only medians above.

**Decision.** Use upstream llama.cpp as the first portable GGUF chat and vision backend. Keep direct MLX-VLM available on Apple Silicon for MLX checkpoints. On this Mac the Unsloth fork was about 6% ahead of upstream on median warm decode for the same 4B file. All four paths produced the same answers on these fixtures. Native MLX and headless llama.cpp both completed inference outside Studio's HTTP server. This initial comparison used Studio’s installed Python libraries. A subsequent vision, benchmark and training run passed in Whisperpunk’s independently pinned MLX environment. [Standalone engine results](fast-turns-and-training.md) [llama.cpp vision support](https://github.com/ggml-org/llama.cpp/blob/master/docs/multimodal.md) · [Unsloth's llama.cpp fork](https://github.com/unslothai/llama.cpp) · [MLX-VLM](https://github.com/Neywa-Labs/mlx-vlm)

## Dictation

Whisperpunk's Default speech engine is a Metal-enabled Handy `transcribe.cpp` worker running Nemotron 3.5 ASR Streaming 0.6B Q8_0. It feeds new PCM to an ongoing session. The EN + RU policy checks the detected language tags and can retry a disallowed guess. The installed app path and the Hugging Face snapshot already refer to the same file. [Speech sidecar](../src-tauri/nemotron-sidecar/Cargo.toml) · [Language handling](../src-tauri/nemotron-sidecar/src/language.rs) · [Handy model card](https://huggingface.co/handy-computer/nemotron-3.5-asr-streaming-0.6b-gguf)

Studio's audio.cpp v0.9.6 also streams this model over a full-duplex PCM connection. Its 930,625,888-byte Q8 package differs from Handy's 751,094,240-byte Q8. Their SHA-256 digests are respectively `c58b62c1bdd6c5d7b14b08126c5bd16c1289fee6e0d6ac0761dbd3aa6d714935` and `b94545b313b3223fda7b2857a52681da813935c2127643d1e9ff0c23d988089c`. Matching names and bit depths do not imply matching tensor layouts. The audio.cpp benchmark used the published package and symlinks to its required metadata in the shared cache.

| Speech path | English first text / after release | Russian first text / after release |
| --- | ---: | ---: |
| Current Whisperpunk worker | 2.18 s / 0.07 s | 1.66 s / 0.19 s |
| Headless audio.cpp Metal | 1.77 s / 0.22 s | 1.05 s / 0.93 s |

These medians cover two repeated, paced synthetic recordings per language and engine. Both kept the opening words. The current worker included the final period. Audio.cpp returned the same words without a final period and one Russian finish took 1.71 s. Keep the current default. A switch should beat it on the user's bilingual recordings, cancellation, mixed-language text and release latency as well as early previews. [Reproducible paced speech benchmark](../scripts/benchmark-studio-asr.py) · [audio.cpp live PCM API](https://github.com/0xShug0/audio.cpp/blob/main/app/server/api.md)

## Generative media and packaging

Headless audio.cpp on Metal produced a non-silent 24 kHz Pocket TTS WAV from text. It also produced a separate WAV using a synthetic macOS reference voice. That verifies the voice-conditioning path; similarity to a target speaker was not scored. The audio package needs its companion voice files. Temporary hard links preserved the expected package layout without copying model bytes. [audio.cpp](https://github.com/0xShug0/audio.cpp)

The installed MiniMax Music 3 GGUF package generated a non-silent, two-second, 44.1 kHz clip from an original lyric in 75.38 seconds. This single run used four requested inference steps. That is a model the picker should label “runs slowly” on this Mac. A green fit indicator based on weight size alone would give the wrong impression. [MiniMax Music 3 GGUF model card](https://huggingface.co/audio-cpp/MiniMax-Music3-GGUF)

Use MFLUX as the first Apple-native image-generation candidate. Its installed tools are distinct from the vision projector used to read screenshots. We found no identified diffusion checkpoint in the local Studio catalog for an image-generation comparison. Before packaging, generate the same prompt and seed at the same resolution, steps and precision through both routes and compare time, peak memory and output quality. Keep music, image generation, speech synthesis and training optional downloads. [MFLUX](https://github.com/mflux-community/mflux)

## Voice decisions

The installed action selector uses Intern-Decision-2B with PyTorch MPS. With a frozen target inventory, its dry run selected Calculator in English and Russian, selected mute, and declined both a negated and a compound command. A repeated Calculator request also selected the correct app. The first request took 24.63 seconds; the repeat took 6.21 seconds. These timings include selecting the action and its target. No actions were executed. [Current selector](../scripts/intern-decision.py) · [Frozen targets](../tests/fixtures/mac-targets.json)

A separate headless trial used the already installed D3 Nano and `mlx-decision` 1.0.0. It classified a transcript into dictate, act, ask, or request clarification. It matched 7 of 8 distinct synthetic cases and repeated the English app-opening label consistently. Warm median latency was 0.54 seconds. A deliberately vague Russian “С этим, ну ты понимаешь” received “ask” instead of “clarify.” D3 classified intent only. It did not select a concrete Mac target. Keep the explicit shortcuts and use ambiguous bilingual examples in the first training recipe. [Native MLX decision runtime](https://github.com/armbues/mlx-decision)

## How model selection should work

The installed Studio catalog returned 19 candidates. Its discovery sources include the configured model directory, Hugging Face snapshots and Ollama blobs. Whisperpunk now compares the tensor layers and file sizes behind installed Ollama tags. On this Mac, `qwen3.5:4b` and `whisperpunk-vision:latest` share exactly 3,324,162,336 bytes of model and projector. The latter is the preset defined by the repository's Modelfile. Its parameters set temperature to 0.2 and context to 8,192. The original tag sets temperature to 1. Models exposes both names and preserves the separate configurations. Its inventory reads the manifests and file metadata without copying or rehashing the weight files on every refresh. [Whisperpunk’s preset](../scripts/vision.Modelfile) · [Ollama model definitions](https://docs.ollama.com/modelfile)

“Unsloth” identifies a publisher, quantization recipe or serving application. “MLX” can refer to the Apple framework and its checkpoint format. Unsloth publishes several formats. Mixed-precision GGUF conversions may protect sensitive tensors, with results depending on the model, quantization and task. A model card result is evidence for that specific export. For a green rating, evaluate the same base revision on Whisperpunk's coding, OCR, bilingual dictation or routing fixtures, then choose the smallest variant that meets the measured target. [Unsloth Dynamic GGUFs](https://unsloth.ai/blog/dynamic-v2) · [Hugging Face GGUF metadata](https://huggingface.co/docs/hub/en/gguf)
