# Selflayer Live and LFM3-Omni on the M4

**Keep Nemotron and GLiDE in control.** Omni can answer a spoken question using the order of events in a video. It also suggested a valid operation for nine of ten inputs that should produce no action. The best use to explore is an on-demand visual question, with the independent speech and Accessibility checks retained for computer control.

## Command decisions

| Warm path | English correct | Russian correct | Unwanted proposals | Median over 20 valid requests |
| --- | ---: | ---: | ---: | ---: |
| Nemotron + phrase guard + GLiDE | 10/10 | 6/10 | 0/10 | 589 ms |
| Omni, 320 × 224 | 9/10 | 9/10 | 9/10 | 1,013 ms |
| Omni, 160 × 96 | 9/10 | 9/10 | 9/10 | 772 ms |

Live abstained on four Russian requests. Short imperatives were difficult for Nemotron, including «Прокрути вниз», which became «Прокруте вниз». Both Omni sizes chose up for “Scroll down” and left for “Do not scroll up”. The English cancellation produced an out-of-vocabulary label and was treated as no action. These are direct model proposals compared with the guarded pipeline. No commands were executed.

## Transcription

| Audio-only prompt | English exact | English WER | Russian exact | Russian WER |
| --- | ---: | ---: | ---: | ---: |
| Nemotron EN/RU | 19/20 | 1.1% | 15/20 | 9.1% |
| Omni, Perform ASR in English or Russian | 19/20 | 1.1% | 14/20 | 12.1% |
| Omni, correct language specified | 18/20 | 2.2% | 13/20 | 13.6% |
| Omni, free-form verbatim instruction | 19/20 | 1.1% | 0/20 | 136.4% |

The free-form prompt often translated Russian into English. WER can exceed 100% when a response inserts extra words. The bilingual ASR wording was an exploratory follow-up on the same clips. The Russian difference between the bilingual prompt and Nemotron was two word edits across 66 reference words. Retest with real speakers before drawing broader conclusions.

## Simultaneous audio and video

| Input | Complete questions | Replay median / p95 | Deadlines missed |
| --- | ---: | ---: | ---: |
| First vs last color, 320 × 224, 2 updates/s | 8/8 | 912 / 1,262 ms | 29/29 |
| First vs last color, 160 × 96, 2 updates/s | 4/8 | 771 / 1,030 ms | 28/29 |
| Left vs right color, 160 × 96, 1 request/s | 8/8 | 274 / 441 ms | 0/8 |

For temporal questions, separate complete-clip calls took a median 844 ms at 320 × 224 and 480 ms at 160 × 96. The smaller input always produced red. A paced replay of the same 16 seconds of media ended 13.9 s behind the final window at full resolution and 9.8 s behind at reduced resolution. The spatial follow-up used eight independent clips with static split colors and spoken questions. It changed the task as well as the cadence, so it cannot establish sustained one-hertz temporal performance. This tests bounded clips in memory. It does not establish continuous microphone and display capture, natural conversations or native duplex streaming.

In the main pass the MLX allocator peaked at 2.20 GB. That excludes non-MLX process memory. Importing mlx-vlm took 5.92 s, loading the checkpoint took 2.06 s and the first action inference took 1.11 s. This was a fresh process after a smoke test, with filesystem and shader caches potentially warm.

### LFM3-Omni-2B MLX 4-bit · local comparison, 17 December 2026

**Method.** MacBook Air, M4, 32 GB. The [4-bit checkpoint](https://huggingface.co/LiquidAI/LFM3-Omni-2B-MLX-4bit) ran directly in Studio’s Python environment with MLX 0.32.5 and mlx-vlm 0.8.4. The downloaded model and audio tokenizer totaled 2.11 GB. Both SHA-256 values matched the Hugging Face blob identifiers. The test ran offline and workers exited between passes.

- Each language used one macOS voice (Samantha or Milena), 16 kHz mono and 700 ms of trailing silence. Ten valid commands, five cases requiring no action and five dictation sentences per language. No personal audio, actual screen content or UI actions. Repeated voices, small samples and synthetic windows limit generalization.
- Live used the installed Nemotron 3.5 streaming Q8 sidecar in EN/RU mode with one final utterance, the actual Rust phrase gate, and the installed version of GLiDE 0.8B with a 0.4 margin. Same simulated window with all seven operations available and one change. Omni received audio and four RGB frames of a synthetic window with a moving scroll thumb, plus the action choices. Its decisions were evaluated directly. An out-of-vocabulary response counted as no action. A production integration would still require independent authorization and target checks.
- Latency starts with a complete in-memory utterance. Warm model calls include preprocessing and decoding. Live counts ASR plus routing for phrases that pass its guard. Capture, waiting for silence, loading, Accessibility, window validation and execution are excluded. Live normally starts a fresh GLiDE worker while listening. Timings here isolate inference with loaded models. Single sequential runs are sensitive to other work on the Mac.
- ASR was a separate audio-only pass. Exact matches ignore case, punctuation, ё/е and spelling nine as a digit. WER is total word edits divided by reference words. An explicitly supplied language is an advantage over automatic bilingual recognition. [Liquid’s card](https://huggingface.co/LiquidAI/LFM3-Omni-2B) lists Russian under text and omits it from the speech list.
- For joint understanding, reverse the red and blue halves of a two-second clip and independently ask which came first or last in either language. All eight answers are scored separately from the timing replay. The replay feeds four frames and synchronized audio at a time, advancing one frame every 500 ms. A missed deadline includes any backlog. Each invocation recomputes its window. The output token stream does not implement incremental input. The first default-output probe produced empty text for all eight questions. Text-only decoding suppresses the two speech-start tokens.

## Reproduce

Run from the checkout with both checkpoints cached, the Selflayer macOS app installed and the two macOS voices available. The [benchmark](../tests/benchmark_omni.py) creates synthetic WAVs and compiles a copy of the current Rust phrase guard in the scratch directory. The local JSON report `comparison-results/lfm3-omni-mlx-4bit.json` includes pinned model revisions, transcripts, decisions and individual timings. The comparison-results directory is ignored by Git.

```sh
scratch=$(mktemp -d)
for pass in baseline omni small spatial report; do
  "$HOME/.unsloth/studio/unsloth_studio/bin/python" -IB tests/benchmark_omni.py "$pass" "$scratch" || break
done
```
