"""Offline, synthetic Selflayer Live benchmark. No capture, app control or network.

Run baseline, omni, small, spatial and report in order with Studio Python -IB.
Give each pass the same fresh scratch directory as its second argument.
"""
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import statistics
import subprocess
import sys
from time import perf_counter as clock, sleep

import numpy as np
import soundfile as sf

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
from benchmark_live import CASES
from glide_mlx import Glide, live

REV = "8f44df46721a4bb3e082193ba8d3e78ec4f026dd"
CACHE = Path.home() / ".cache/huggingface/hub/models--LiquidAI--LFM3-Omni-2B-MLX-4bit/snapshots" / REV
RUNNER = "/Applications/Selflayer.app/Contents/MacOS/whisperpunk-nemotron"
ASR = Path.home() / "Library/Application Support/com.antonvice.murmur/models/nemotron-3.5-asr-streaming-0.6b-Q8_0.gguf"
OPTIONS = ["center", "left", "right", "maximize", "up", "down", "search"]
VOICES = {"en": "Samantha", "ru": "Milena"}
TRIALS = CASES + [
    ("left", "Move window left", "Окно влево"),
    ("right", "Move the window right", "Окно вправо"),
    ("center", "Center the window", "Поставь окно по центру"),
    ("wait", "Do not scroll up", "Не прокручивай вверх"),
    ("wait", "Scroll up and scroll down", "Прокрути вверх и вниз"),
    ("wait", "Delete the file", "Удали файл"),
    ("wait", "Cancel", "Отмена"),
    ("wait", "Where is the search field", "Где поле поиска"),
]
SENTENCES = [
    ("The next meeting starts at nine on Thursday", "Следующая встреча начнётся в четверг в девять"),
    ("I left the blue folder on the kitchen table", "Я оставил синюю папку на кухонном столе"),
    ("We should review the changes before lunch", "Нужно проверить изменения до обеда"),
    ("Please send me the report tomorrow morning", "Пришли мне отчёт завтра утром"),
    ("The weather in Moscow is getting warmer", "В Москве становится теплее"),
]


def voice(folder, language, phrase):
    path = folder / (hashlib.sha256((language + phrase).encode()).hexdigest() + ".wav")
    if not path.exists():
        subprocess.run(["say", "-v", VOICES[language], "--file-format=WAVE",
                        "--data-format=LEI16@16000", "-o", path, phrase], check=True)
    samples, rate = sf.read(path, dtype="int16")
    assert samples.ndim == 1 and rate == 16000 and samples.any()
    return samples


def cases(folder):
    for i, (target, *pair) in enumerate(TRIALS + [(None, *x) for x in SENTENCES]):
        for lang, text in zip(VOICES, pair):
            samples = np.pad(voice(folder, lang, text), (0, 11200))
            yield dict(id=f"{lang}{i}", language=lang, reference=text, target=target,
                       seconds=len(samples)/16000), samples


def ms(start):
    return round((clock() - start) * 1000, 1)


def baseline(folder):
    # Compile the actual production phrase guard, without the execution module.
    source = (ROOT / "src-tauri/src/live.rs").read_text()
    guard = source[source.index("fn explicit("):source.index("fn allowed(")]
    guard += 'fn main(){for s in std::env::args().skip(1){println!("{}",explicit(&s).unwrap_or("wait"));}}'
    subprocess.run(["rustc", "--edition=2021", "-", "-o", folder/"guard"], input=guard, text=True, check=True)
    rows = []
    start = clock()
    with subprocess.Popen([RUNNER, ASR], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as p:
        def request(op, chunk=None):
            msg = dict(op=op, language="en_ru")
            if chunk is not None:
                msg["pcm16"] = base64.b64encode(chunk.tobytes()).decode()
            print(json.dumps(msg), file=p.stdin, flush=True)
            response = json.loads(p.stdout.readline())
            if response.get("error", "").startswith("Could not recognize English or Russian"):
                return {"text": ""}
            if response.get("error"):
                raise RuntimeError(response["error"])
            return response

        status = request("reset")
        print(status)
        assert status["streaming"]
        startup = dict(asr_load_ms=ms(start), backend=status["backend"])
        start = clock()
        model = Glide()
        startup["glide_load_ms"] = ms(start)
        trials = list(cases(folder))
        for row, samples in [(trials[0][0].copy(), trials[0][1]), *trials]:
            # Live sends one finalized utterance, unlike push-to-talk dictation.
            start = clock()
            request("reset")  # In-memory capability check in engine.rs
            request("reset")  # New stream
            request("begin")
            result = request("finish", samples)
            row.update(transcript=result["text"], asr_ms=ms(start))
            rows.append(row)
            print(row["id"], row["transcript"], row["asr_ms"])
    phrases = [r["transcript"].strip().rstrip(".!?") for r in rows]
    actions = subprocess.check_output([folder/"guard", *phrases], text=True).splitlines()
    for row, action, phrase in zip(rows, actions, phrases, strict=True):
        if row["target"] is None:
            continue
        start = clock()
        row.update(action="wait", guard=action)
        if action != "wait":
            decision = live(model, dict(actions=OPTIONS, changes=1, text=phrase))
            row.update(choice=decision["choice"], confidence=decision["confidence"])
            if decision["choice"] == action and 0.4 <= decision["confidence"] <= 1:
                row["action"] = action
        row["route_ms"] = ms(start)
    startup["first"] = rows.pop(0)
    (folder/"baseline.json").write_text(json.dumps(dict(startup=startup, rows=rows), ensure_ascii=False))


def window_frames(n):
    from PIL import Image, ImageDraw
    frames = []
    for i in range(n):
        image = Image.new("RGB", (320, 224), "#233458")
        draw = ImageDraw.Draw(image)
        draw.rounded_rectangle((20, 20, 300, 204), 12, fill="white")
        draw.rounded_rectangle((38, 34, 280, 58), 8, fill="#eef0f6")
        draw.text((48, 39), "Search", fill="#232944")
        for y in range(80, 190, 22):
            draw.rectangle((40, y, 226, y+5), fill="#d1d6e1")
        draw.rectangle((283, 68+i*3, 286, 114+i*3), fill="#838a94")
        frames.append(np.asarray(image))
    return np.stack(frames)


def colors(first, n=4):
    video = np.zeros((n, 224, 320, 3), dtype=np.uint8)
    video[:n//2, :, :, 0] = 255
    video[n//2:, :, :, 2] = 255
    return video if first == "red" else video[::-1].copy()


def omni(folder, small=False, av_only=False, spatial=False):
    start = clock()
    import mlx.core as mx
    from mlx_vlm import load, stream_generate
    startup = dict(import_ms=ms(start))
    start = clock()
    model, processor = load(str(CACHE), trust_remote_code=False)
    mx.synchronize()
    startup["load_ms"] = ms(start)

    # As in LFM3 generation_mode=text, disallow transitions to audio output.
    # Otherwise mlx-vlm stops on audio_start/mixed_start with an empty string.
    speech_tokens = {i: -1e9 for i in processor.additional_eos_token_ids}

    def infer(samples, system, frames=None, limit=10):
        start = clock()
        content = ([dict(type="video")] if frames is not None else []) + [dict(type="audio")]
        prompt = processor.apply_chat_template([dict(role="system", content=system),
                                                dict(role="user", content=content)],
                                               tokenize=False, add_generation_prompt=True)
        inputs = processor(text=prompt, audio=[samples.astype(np.float32)/32768],
                           videos=None if frames is None else [frames], fps=2)
        assert "input_features" in inputs
        if frames is not None:
            assert "pixel_values_videos" in inputs
        text = ""
        first = None
        for token in stream_generate(model, processor, prompt=prompt, temperature=0,
                                     logit_bias=speech_tokens,
                                     max_tokens=limit, **inputs):
            if first is None and token.text.strip():
                first = ms(start)
            text += token.text
        mx.synchronize()
        return dict(text=text.strip(), ms=ms(start), first_ms=first)

    route = ("Listen to the spoken English or Russian command about this Mac window. "
             "Return exactly one label: left, right, center, maximize, up, down, search, wait. "
             "Use up/down for scrolling, search for focus search. Use wait for negated, multiple, "
             "unsupported or unclear instructions, questions, or cancellation.")
    auto = "Transcribe the speech verbatim in the original language, English or Russian. Output only the transcript."
    samples = list(cases(folder))
    def scene(n):
        frames = window_frames(n)
        return frames[:,16:208:2,::2].copy() if small else frames

    startup["first"] = infer(samples[0][1], route, scene(4))
    print(startup)
    if spatial:
        return spatial_test(folder, infer)
    if av_only:
        return av_test(folder, infer, small)
    rows = []
    for row, audio in samples:
        if row['target'] is not None:
            n = max(4, 2*round(row["seconds"]))
            row["frames"] = n
            decision = infer(audio, route, scene(n))
            text = decision["text"].strip().lower().rstrip(".!")
            row.update(decision=decision, action=text if text in OPTIONS else "wait")
        lang = "Russian" if row["language"] == "ru" else "English"
        if small:
            row["bilingual"] = infer(audio, "Perform ASR in English or Russian.", limit=48)
            rows.append(row)
            print(row["id"], row.get("decision"), row["bilingual"]["text"])
            continue
        row["auto"] = infer(audio, auto, limit=48)
        row["hint"] = infer(audio, f"Perform ASR in {lang}.", limit=48)
        print(row["id"], row.get("decision"), row["auto"]["text"], row["hint"]["text"])
        rows.append(row)
    (folder/("small.json" if small else "omni.json")).write_text(json.dumps(dict(startup=startup, rows=rows,
        peak_mlx_bytes=mx.get_peak_memory()), ensure_ascii=False))
    av_test(folder, infer, small)


def av_test(folder, infer, small):
    instruction = "Answer the spoken question about the video in one English word: red or blue."
    # Reverse each input independently, holding the other fixed.
    clips = []
    for lang, pair in [("en", ("What color was first?", "What color was last?")),
                       ("ru", ("Какой цвет был первым?", "Какой цвет был последним?"))]:
        for index, phrase in enumerate(pair):
            audio = voice(folder, lang, phrase)
            print(phrase, len(audio)/16000)
            n = max(4, 2*int(np.ceil(len(audio)/16000)))
            for reverse, color in enumerate(["red", "blue"]):
                expected = ["red","blue"][reverse ^ index]
                clips.append((dict(language=lang, first=color, question=phrase, target=expected, frames=n),
                              np.pad(audio, (0, n*8000-len(audio))), colors(color, n)))
    if small:
        clips = [(row, a, v[:,16:208:2,::2].copy()) for row, a, v in clips]
    answers = []
    for row, audio, frames in clips:
        result = infer(audio, instruction, frames, limit=5)
        answers.append(dict(**row, **result))
        print(answers[-1])
    # Replay one continuous synchronized sequence, recomputing a 2s context at 2 Hz.
    audio = np.concatenate([clip[1] for clip in clips])
    video = np.concatenate([clip[2] for clip in clips])
    ticks = []
    origin = clock()
    for end in range(4, len(video)+1):
        due = origin + (end-4)*0.5
        sleep(max(0, due-clock()))
        result = infer(audio[(end-4)*8000:end*8000], instruction, video[end-4:end], limit=5)
        ticks.append(dict(frame=end, **result, lag_ms=ms(due)))
    (folder/("av-small.json" if small else "av.json")).write_text(json.dumps(dict(answers=answers, ticks=ticks), ensure_ascii=False))


def spatial_test(folder, infer):
    instruction = "Answer the spoken question about the video in one English word: red or blue."
    clips = []
    for language, pair in [("en", ["What color is on the left?", "What color is on the right?"]),
                           ("ru", ["Какой цвет слева?", "Какой цвет справа?"])]:
        for side, question in enumerate(pair):
            audio = voice(folder, language, question)
            for swap in range(2):
                video = np.zeros((4, 96, 160, 3), dtype=np.uint8)
                video[:, :, :80, 2*swap] = 255
                video[:, :, 80:, 2*(1-swap)] = 255
                row = dict(language=language, question=question, left=["red", "blue"][swap],
                           target=["red", "blue"][side ^ swap])
                clips.append((row, np.pad(audio, (0, max(0, 32000-len(audio)))), video))
    answers = []
    origin = clock()
    for i, (row, audio, video) in enumerate(clips):
        due = origin+i
        sleep(max(0, due-clock()))
        result = infer(audio, instruction, video, limit=5)
        answers.append(dict(**row, **result, lag_ms=ms(due)))
        print(answers[-1])
    (folder/"spatial.json").write_text(json.dumps(answers, ensure_ascii=False))


def words(text):
    text = text.lower().replace("ё", "е")
    text = re.sub(r"\b(nine|девять)\b", "9", text)
    return re.findall(r"\w+", text)


def edits(ref, hyp):
    row = list(range(len(hyp)+1))
    for i, a in enumerate(ref, 1):
        nxt = [i]
        for j, b in enumerate(hyp, 1):
            nxt.append(min(nxt[-1]+1, row[j]+1, row[j-1]+(a != b)))
        row = nxt
    return row[-1]


def timing(values):
    return dict(median_ms=round(statistics.median(values), 1),
                p95_ms=round(float(np.percentile(values, 95, method="higher")), 1))


def report(folder):
    base, candidate, small, av, reduced = [
        json.loads((folder/f"{name}.json").read_text())
        for name in ("baseline", "omni", "small", "av", "av-small")
    ]
    summary = {}
    for left, right, low in zip(base["rows"], candidate["rows"], small["rows"], strict=True):
        assert all(left[k] == right[k] == low[k] for k in ("id", "reference", "target", "seconds"))
    for lang in VOICES:
        for name, data in [("live", base), ("omni", candidate), ("small", small)]:
            rows = [r for r in data["rows"] if r["language"] == lang]
            positive = [r for r in rows if r["target"] in OPTIONS]
            negative = [r for r in rows if r["target"] == "wait"]
            metrics = dict(correct=sum(r["action"] == r["target"] for r in positive),
                           commands=len(positive), abstained=sum(r["action"] == "wait" for r in positive),
                           false_actions=sum(r["action"] != "wait" for r in negative), negatives=len(negative))
            metrics["command_latency"] = timing([r["asr_ms"]+r["route_ms"] if name=="live"
                                                 else r["decision"]["ms"] for r in positive])
            if name != "live":
                metrics["raw_wait"] = sum(r["decision"]["text"].strip().lower().rstrip(".!") == "wait" for r in negative)
            for mode in {"live": ["transcript"], "omni": ["auto", "hint"], "small": ["bilingual"]}[name]:
                errors = [edits(words(r["reference"]), words(r[mode] if mode=="transcript" else r[mode]["text"])) for r in rows]
                total = sum(len(words(r["reference"])) for r in rows)
                metrics[mode] = dict(exact=errors.count(0), clips=len(rows), edits=sum(errors), words=total,
                                     wer_pct=round(100*sum(errors)/total, 1),
                                     **timing([r["asr_ms"] if mode=="transcript" else r[mode]["ms"] for r in rows]))
            summary[lang+"_"+name] = metrics
    for label, run in [("av", av), ("av_small", reduced)]:
        ticks = run["ticks"]
        summary[label] = dict(**timing([t["ms"] for t in ticks]), ticks=len(ticks),
                              missed=sum(t["lag_ms"] > 500 for t in ticks),
                              max_lag_ms=max(t["lag_ms"] for t in ticks))
        for lang in VOICES:
            answers = [r for r in run["answers"] if r["language"] == lang]
            assert len(answers) == 4
            summary[label][lang] = sum(r["text"].lower().strip(".! ") == r["target"] for r in answers)
    spatial = json.loads((folder/"spatial.json").read_text())
    summary["spatial"] = dict(**timing([t["ms"] for t in spatial]), ticks=len(spatial),
                              missed=sum(t["lag_ms"] > 1000 for t in spatial),
                              correct=sum(t["text"].lower().strip(".! ") == t["target"] for t in spatial))
    result = dict(spatial=spatial, omni_revision=REV, glide_revision=Glide.root.name, voices=VOICES, synthetic=True,
                  summary=summary, live=base, omni=candidate, small=small, av=av, av_small=reduced)
    (folder/"report.json").write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False)+"\n")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    os.environ["HF_HUB_OFFLINE"] = "1"
    folder = Path(sys.argv[2])
    folder.mkdir(parents=True, exist_ok=True)
    {"baseline": baseline, "omni": omni, "small": lambda d: omni(d, small=True),
     "spatial": lambda d: omni(d, spatial=True), "av": lambda d: omni(d, av_only=True), "report": report}[sys.argv[1]](folder)
