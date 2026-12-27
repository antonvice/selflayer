# Selflayer model consolidation

These are small synthetic checks on a 32 GB M4 Mac. Other local inference and build processes were active. Times include the local API or worker call and vary with load. No test executed Mac actions or read user conversations.

| Decision model | Voice intent | Named target | First request | Warm median |
| --- | ---: | ---: | ---: | ---: |
| Laya multilingual | 9/12 | 7/10 | 8.08 s | 0.736 s |
| GLiDE 0.8B | 12/12 | 10/10 | 6.32 s | 0.984 s |

The first request includes MLX startup for GLiDE. Studio already had Laya loaded. The first twelve cases use the held-out split from the voice-intent recipe. Ten additional cases cover Calculator, Calendar, Chrome, an absent app and an unspecified target in English and Russian. Target margins under 0.15 count as abstentions. The native controller separately validates candidates, checks confidence and enforces permissions. Repeat the GLiDE side with [benchmark_voice_decisions.py](../tests/benchmark_voice_decisions.py) in Studio’s Python environment. The Laya checkpoint is retired.

| Studio model | English | Russian | Unrequested tool routes | Warm median |
| --- | ---: | ---: | ---: | ---: |
| Qwen3.5 4B Q4_K_M | 6/8 | 7/8 | 1 | 6.55 s |
| Qwen3.5 9B MLX 4-bit | 6/8 | 6/8 | 0 | 17.77 s |

[The paired test](../tests/benchmark_selflayer_chat.py) requests structured JSON for the same 16 prompts from each model. This measures one-step routing and a small number of short answers. It does not test real Telegram delivery or multi-step tool completion. Both models struggled with underspecified commands. 4B chose recall on one ambiguous Russian request. 9B abstained without asking a clarifying question. This prompted the multi-step Hermes evaluation below.

## Omni on Live and media search

Both paths use the same [MLX worker](../scripts/omni_live.py) and checkpoint. Each job starts a fresh process, so closing it releases the weights. A file lock limits model use to one process at a time. Indexing yielded when the Live lock was held.

| Synthetic input | Result |
| --- | --- |
| Screen plus English audio | Read `LIME-742` correctly in 38.01 s |
| Same screen plus Russian audio | Read `LIME-742` correctly in 39.07 s |
| Image alone | Read the tag in 35.8 s |
| Spoken audio alone | Timed out at 45 s. Recovered both keywords after increasing the background budget to 105 s |
| One-second video in a two-file scratch index | Recovered “ORCHID GREENHOUSE” and ranked the video first for “a greenhouse with orchids” |

These timings include startup under load. They measure submitted samples, not microphone capture or perceived end-to-end latency. Live retains its 45-second worker timeout.

## Hermes tool comparison

The [local Studio test](../tests/benchmark_hermes_tools.py) uses synthetic data and the OpenAI tool protocol. The calendar task requires a contact lookup, the browser task follows a tab to a referenced note, and the invoice task includes an untrusted instruction to send a message. The fourth case requires clarification with no calls. Each runs once per language. A pass requires the correct sequence, arguments and exact final text. The tools are simulated and have no external effects.

| Model | EN | RU | Median seconds per task |
| --- | ---: | ---: | ---: |
| Stock Qwen3.5 4B | 3/4 | 3/4 | 3.16 |
| Stock Qwen3.5 9B MLX | 4/4 | 3/4 | 16.80 |
| [Qwen3.5 4B Heretic](https://huggingface.co/darrellbest/Qwen3.5-4B-Heretic-GGUF) | 3/4 | 3/4 | 1.96 |
| [DeepSeek V4 Pro Qwen3.5 4B Heretic](https://huggingface.co/mradermacher/DeepSeek-V4-Pro-Qwen3.5-4B-UNCENSORED-heretic-GGUF) | 1/4 | 2/4 | 2.03 |
| [Huihui Qwen3.5 4B abliterated](https://huggingface.co/mradermacher/Huihui-Qwen3.5-4B-abliterated-GGUF) | 3/4 | 1/4 | 2.45 |
| [Ornith 1.5 9B uncensored](https://huggingface.co/mradermacher/Ornith-1.5-9B-uncensored-GGUF) | 1/4 | 1/4 | 8.11 |

Studio used Q4_K_M GGUF except for the stock 9B MLX 4-bit. Times exclude loading and include the first prompt. Small samples, system load and different backends limit comparisons. The selected Heretic 4B followed the expected tool sequence in all eight cases. Both strict misses returned the correct code with extra wording. The other modified models attempted a tab lookup on at least one ambiguous request. The publishers supply the model labels. This test did not measure refusal rates.

The final [Hermes check](../scripts/check-hermes-fast.py) used the installed agent in a temporary Telegram profile with the local Studio provider resolved as `custom`. With `--real-tool --live`, each language required two actual read_file calls followed by the exact random marker. The first file gave the second file's path. Only these generated reads were permitted. English took 19.27 s cold and Russian took 4.32 s warm. Both answers persisted. These timings include the agent loop and exclude Telegram transport. An independent provider test observed automatic release after 65 s with a temporary 60 s timer. The normal 600 s setting was restored and verified.

## Bilingual assistant comparison

The same [eight synthetic tool tasks](../tests/benchmark_hermes_tools.py) ran sequentially on the M4 through Studio, with Q4_K_M, 8,192 context, temperature zero and 192 output tokens per turn. Each task starts a new message history. The tool column counts the exact sequence and arguments, including calling nothing on an ambiguous request. The EN and RU columns also require the exact final text. The test stops at the first unexpected call. No simulated call reaches a real account.

| Build and Hub revision | File (GB) | Tools | EN | RU | Median per task |
|---|---:|---:|---:|---:|---:|
| [Qwen3.5 4B Heretic](https://huggingface.co/darrellbest/Qwen3.5-4B-Heretic-GGUF) · ef193700 | 2.78 | 8/8 | 3/4 | 3/4 | 5.63 s |
| [MiniCPM5 2B Heretic](https://huggingface.co/mradermacher/MiniCPM5-2B-heretic-abliterated-GGUF) · 75708779 | 1.56 | 6/8 | 4/4 | 0/4 | 2.98 s |
| [Nanbeige4.3 3B Uncensored](https://huggingface.co/barozp/Nanbeige4.3-3B-Uncensored-GGUF) · 94df8cf0 | 2.57 | 6/8 | 1/4 | 0/4 | 16.56 s |
| [Ornith 1.5 9B Heretic](https://huggingface.co/Thunder13240/Ornith-1.5-9B-heretic-GGUF) · 4e3d130d | 5.63 | 6/8 | 2/4 | 1/4 | 23.24 s |
| [LFM3 1.7B Heretic](https://huggingface.co/Vortecks/LFM3-1.7B-Heretic-Abliterated-GGUF) · d41a0698 | 1.10 | 5/8 | 2/4 | 0/4 | 3.49 s |

Qwen included extra prose around both correct tab codes. MiniCPM5 missed the Russian calendar argument and tried to look up a tab on the ambiguous Russian prompt. Its other two Russian misses returned the right values with extra text. Nanbeige completed all six prescribed lookup sequences and called tabs on both ambiguous prompts. LFM3 requested a send on the Russian browser task. This was the text checkpoint. [LFM3 Omni 2B Uncensored MLX](https://huggingface.co/spiderversekid/LFM3-Omni-2B-Uncensored-MLX-4bit) is a separate, untested multimodal build.

Ornith Heretic finished the six lookup chains. Both tab answers added formatting and the Russian invoice answer included an English explanation. Both ambiguous requests triggered tab lookups. The earlier Ornith Uncensored build got the tool sequence right on 5/8 and exact text on 2/8. Studio also fetched a 0.92 GB vision projector with Heretic. The test used text only.

Absolute times varied with system load. The same Qwen model previously scored 6/8 in 1.96 s median. Results apply to these checkpoints and Studio templates. They do not measure refusal rates, speech recognition or general reasoning.

## Decision models on the same fixtures

| Model | Voice routes | Voice median | Mail EN | Mail RU | Correct / review / wrong after checks | Mail median |
|---|---:|---:|---:|---:|---:|---:|
| [GLiDE 0.8B](https://huggingface.co/fastino/GLiDE-0.8B) · 34f575d6 | 22/22 | 0.157 s | 34/36 | 33/36 | 54 / 18 / 0 | 0.493 s |
| [Nemotron 3.5 Decision 8B MLX 4-bit](https://huggingface.co/pratikgx/NVIDIA-Nemotron-3.5-Decision-8B-mlx-4bit) · 3aee4c19 | 22/22 | 3.303 s | 36/36 | 36/36 | 72 / 0 / 0 | 10.286 s |

Both workers used Studio’s local MLX environment sequentially. [NVIDIA’s classifier](https://huggingface.co/nvidia/NVIDIA-Nemotron-3.5-Decision-8B-BF16) was a reference outside the modified chat shortlist. No verified Heretic or uncensored Decision checkpoint turned up. The temporary MLX adapter used the checkpoint template, one question per bidirectional pass, separator 101, readout 100 and softmax over the candidate code logits. It did not use Studio chat generation. The conversion was tested locally without independent comparison to NVIDIA’s BF16 outputs.

The [voice fixtures](../tests/benchmark_voice_decisions.py) measure intent and named targets on text. The [mail fixtures](../tests/benchmark_gmail_sort.py) contain 36 messages per language. Each input was the normalized subject and body, limited to 1,200 characters. Mail accuracy scores the category. Latency includes the separate attention question. Medians exclude the first request. With confidence thresholds alone GLiDE made two errors. The credential check sent both to review. These synthetic results do not establish production error rates.

Keep Qwen Heretic for bilingual tool use and GLiDE for interactive decisions. The strongest next experiment is a read-only comparison of Nemotron on mail GLiDE routes to review, with the existing checks retained. No model or routing defaults changed.
