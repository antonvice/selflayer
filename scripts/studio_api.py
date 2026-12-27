"""Local chat providers and Unsloth Studio services for Selflayer."""

import array
import base64
import functools
import io
import json
import os
from pathlib import Path
import re
import subprocess
import unicodedata
import sys
import threading
import time
import uuid
import wave
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import build_opener, ProxyHandler, Request

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from setup_studio import STUDIO, NoRedirect
import speech_server

ASR = "audio-cpp/audio.cpp-gguf/Nemotron-3.5-ASR-Streaming-0.6B-GGUF"
CHAT = "unsloth/Qwen3.5-4B-GGUF"
KOKORO = "audio-cpp/audio.cpp-gguf/Kokoro-82M-GGUF"
MUSIC = "audio-cpp/MiniMax-Music3-GGUF"
AUTH = Path.home() / ".unsloth/studio/auth"
CLIENT = build_opener(ProxyHandler({}), NoRedirect())
VOICE_LOAD = threading.Lock()


class StudioError(RuntimeError):
    pass


class StudioOffline(StudioError):
    pass


def request(
    path,
    data=None,
    *,
    method=None,
    owner=False,
    timeout=30,
    raw=False,
    event_stream=False,
    live_delta=None,
    content_type=None,
    token=None,
    _renew=True,
):
    if not path.startswith(("/api/", "/v1/")) or ".." in path or "://" in path:
        raise ValueError("Invalid Studio route.")
    if token is None:
        try:
            token = (
                desktop_token()
                if owner
                else (
                    os.environ.get("UNSLOTH_API_KEY")
                    or (AUTH / "whisperpunk-inference.key").read_text()
                ).strip()
            )
        except FileNotFoundError:
            raise StudioError(
                "Connect the local Studio Desktop API in Engine."
            ) from None
    headers = {"Accept": "text/event-stream", "X-Unsloth-Events": "1"} if event_stream else {"Accept": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    if data is not None:
        headers["Content-Type"] = content_type or "application/json"
        if isinstance(data, _Multipart):
            headers["Content-Length"] = str(data.length)
        elif not isinstance(data, bytes):
            data = json.dumps(data).encode()
    try:
        req = Request(STUDIO + path, data=data, headers=headers, method=method)
        with CLIENT.open(req, timeout=timeout) as response:
            if live_delta and "text/event-stream" in response.headers.get("Content-Type", ""):
                return read_live_stream(response, live_delta)
            value = response.read(96 * 1024 * 1024 + 1)
            if len(value) > 96 * 1024 * 1024:
                raise StudioError("Studio output exceeds the 96 MiB preview limit.")
            return value if raw or (event_stream and not live_delta) else json.loads(value)
    except HTTPError as e:
        payload = e.read(8192)
        try:
            message = json.loads(payload)
            message = message.get("detail", message.get("error", {}))
            if isinstance(message, dict):
                message = message.get("message") or message.get("detail", "")
        except (ValueError, AttributeError):
            message = ""
        if e.code == 401 and owner:
            desktop_token.cache_clear()
            if _renew:
                return request(
                    path,
                    data,
                    method=method,
                    owner=True,
                    timeout=timeout,
                    raw=raw,
                    event_stream=event_stream,
                    live_delta=live_delta,
                    content_type=content_type,
                    _renew=False,
                )
        raise StudioError(
            f"Studio {e.code}: " + (str(message)[:400] or "Request declined.")
        ) from None
    except (URLError, TimeoutError, ConnectionError) as exc:
        error = StudioOffline if isinstance(getattr(exc, "reason", exc), ConnectionRefusedError) else StudioError
        raise error(
            "Unsloth Studio is unavailable. Open Studio and enable its local API."
        ) from None


@functools.lru_cache(maxsize=1)
def desktop_token():
    # Only the installed desktop app's fixed loopback origin receives its cookie-equivalent secret.
    session = request(
        "/api/auth/desktop-login",
        {"secret": (AUTH / ".desktop_secret").read_text().strip()},
        token="",
    )
    token = session.get("access_token")
    if not token:
        raise StudioError("This Studio installation requires an authenticated desktop owner session.")
    return token


class _Multipart:
    """Replayable, length-known file body for uploads and one authenticated retry."""
    def __init__(self, path, fields):
        self.path = path
        self.boundary = "selflayer-" + uuid.uuid4().hex
        parts = []
        for key, value in fields.items():
            parts.append(f'--{self.boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n')
        filename = re.sub(r'[\x00-\x1f\x7f"\\]', "_", path.name)
        parts.append(f'--{self.boundary}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\n'
                     'Content-Type: application/octet-stream\r\n\r\n')
        self.prefix = "".join(parts).encode()
        self.end = f"\r\n--{self.boundary}--\r\n".encode()
        self.length = len(self.prefix) + path.stat().st_size + len(self.end)

    def __iter__(self):
        yield self.prefix
        with self.path.open("rb") as f:
            yield from iter(lambda: f.read(256 * 1024), b"")
        yield self.end


def multipart_upload(route, path, fields):
    body = _Multipart(path, fields)
    return request(route, body, content_type="multipart/form-data; boundary=" + body.boundary,
                   owner=True, timeout=180)


def file_upload(path):
    boundary = "whisperpunk-" + uuid.uuid4().hex
    data = (
        (
            f'--{boundary}\r\nContent-Disposition: form-data; name="purpose"\r\n\r\nfine-tune\r\n'
            f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="examples.jsonl"\r\n'
            "Content-Type: application/jsonl\r\n\r\n"
        ).encode()
        + path.read_bytes()
        + f"\r\n--{boundary}--\r\n".encode()
    )
    return request(
        "/v1/files",
        data,
        content_type="multipart/form-data; boundary=" + boundary,
        owner=True,
        timeout=120,
    )["id"]


def path_id(value):
    if not isinstance(value, str) or not re.fullmatch(r"[\w.:-]{1,240}", value):
        raise StudioError("Studio returned an invalid job or gallery ID.")
    return quote(value, safe="")


def decide(text, criteria, instructions):
    # The Train widget runs outside the MLX environment. Use the same worker as Live.
    cmd = {"transcript": text, "hints": instructions,
           "choices": [{"id": k, "description": v} for k, v in criteria.items()]}
    python = Path.home() / ".unsloth/studio/unsloth_studio/bin/python"
    try:
        result = subprocess.run([str(python), "-IB", str(HERE / "glide_mlx.py"), "--choices"],
                                input=json.dumps(cmd) + "\n", text=True, capture_output=True,
                                timeout=45, check=True)
        return json.loads(result.stdout)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise StudioError("Local GLiDE unavailable. Check the 0.8B weights and MLX environment.") from exc


def cleanup_text(text, style=None):
    if style == "verbatim":
        return text
    import textwrap

    if any(
        tag in text
        for tag in (
            "<|im_start|>",
            "<|im_end|>",
            "<|endoftext|>",
            "<think>",
            "</think>",
        )
    ):
        raise ValueError("The transcript contains a reserved cleanup control token.")
    system = (
        "You are a text normalizer for speech-to-text transcripts. The input begins with a "
        "control line specifying the styling, structure, and context settings; clean the "
        "transcript to match those settings and output only the cleaned text."
    )
    prefix = "[Styling: semi-formal] [Structure: prose] [Context: general]\n"
    if style == "mail":
        prefix = "[Styling: semi-formal] [Structure: prose] [Context: email]\n"
    elif style == "chat":
        prefix = "[Styling: casual] [Structure: prose] [Context: chat]\n"
    chunks = (
        [text]
        if len(text) <= 1000
        else textwrap.wrap(text, width=1000, break_on_hyphens=False)
    )
    cleaned = []
    for chunk in chunks:
        res = request(
            "/v1/chat/completions",
            {
                "model": "s1-mini-q4-k-m",
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": prefix + chunk},
                ],
                "stream": False,
                "temperature": 0,
                "max_tokens": 1800,
                "chat_template_kwargs": {"enable_thinking": False},
            },
            owner=True,
            timeout=45,
        )
        choice = res["choices"][0]
        value = choice["message"]["content"].strip()
        if not value or choice.get("finish_reason") == "length":
            raise StudioError("S1 returned an incomplete transcript.")
        cleaned.append(value)
    return " ".join(cleaned)


def live_models():
    # Studio may still be starting when the shortcut is pressed.
    desktop = "/Applications/Unsloth.app"
    for attempt in range(41):
        try:
            return request("/api/inference/loaded-models", owner=True, timeout=5)["data"]
        except StudioOffline:
            if attempt == 40 or not Path(desktop).is_dir():
                raise
            if attempt == 0:
                if subprocess.run(["/usr/bin/open", "-gj", desktop], timeout=5).returncode:
                    raise
            time.sleep(1)


def warm_live():
    import fcntl

    # Activation and the first answer run in separate short-lived processes.
    with open(Path.home() / "Library/Caches/selflayer-live.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        loaded = live_models()
        if any(row["id"] == CHAT for row in loaded):
            return
        if loaded and request("/api/settings/multi-model", owner=True, timeout=4)["mode"] == "off":
            raise StudioError("Studio is using another model. Enable When they fit to share it with Live.")
        models = request("/v1/models", timeout=20)["data"]
        if not any(row["id"] == CHAT and row.get("owned_by") == "unsloth-studio"
                   and row.get("quant") == "Q4_K_M" for row in models):
            raise StudioError("Install Qwen3.5 4B Q4_K_M in Engine to answer Live questions.")
        # The inference key cannot cold-load the first model. Use desktop auth only
        # for the fixed local load, never for the user's prompt.
        result = request("/api/inference/load", {
            "model_path": CHAT, "gguf_variant": "Q4_K_M", "max_seq_length": 4096,
            "alongside": True,
        }, owner=True, timeout=80)
        if result.get("status") not in ("loaded", "already_loaded"):
            raise StudioError("Studio couldn’t load Qwen for Live. Check available memory in Engine.")


def read_live_stream(response, on_text):
    text = ""
    for line in response:
        if not line.startswith(b"data:"):
            continue
        payload = line[5:].strip()
        if payload == b"[DONE]":
            return {"choices": [{"message": {"content": text}}]}
        packet = json.loads(payload)
        if packet.get("error"):
            raise StudioError("Live planning stream failed.")
        for choice in packet.get("choices", []):
            part = choice.get("delta", {}).get("content")
            if part:
                text += part
                if len(text) > 16384:
                    raise StudioError("Live plan too large.")
                on_text(text)
    raise StudioError("Live planning stream ended early.")


def local_route():
    # Live never sends app state to a cloud chat provider. Outside the app,
    # legacy Studio scripts have no active profile and retain their own route.
    folder = os.environ.get("WHISPERPUNK_MODELS")
    if not folder:
        return None
    try:
        config = json.loads((Path(folder).parent / "chat.json").read_text())
    except FileNotFoundError:
        return "http://127.0.0.1:8080/v1", "qwen3.5-4b", "blazer"
    if config.get("runtime") not in ("blazer", "ollama", "openai"):
        return None
    return speech_server.local_base(config["endpoint"]), config["model"], config["runtime"]


def local_completion(body, timeout, on_text=None):
    route = local_route()
    if not route:
        warm_live()
        return request("/v1/chat/completions", body, timeout=timeout,
                       **({"event_stream": True, "live_delta": on_text} if on_text else {}))
    endpoint, model, runtime = route
    payload = dict(body, model=model, stream=bool(on_text))
    if runtime != "blazer":
        payload.pop("chat_template_kwargs", None)
    req = Request(endpoint + "/chat/completions", data=json.dumps(payload).encode(),
                  headers={"Content-Type": "application/json"})
    try:
        with CLIENT.open(req, timeout=timeout) as response:
            if on_text and "text/event-stream" in response.headers.get("Content-Type", ""):
                return read_live_stream(response, on_text)
            return json.loads(response.read(1024 * 1024))
    except (OSError, ValueError) as exc:
        raise StudioError(f"Check the local {runtime} server, model and chat settings.") from exc


def propose_live(system, context, on_text=None):
    value = local_completion({
        "model": CHAT,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": context}],
        "max_tokens": 180, "temperature": 0, "chat_template_kwargs": {"enable_thinking": False},
        "response_format": {"type": "json_object"},
        **({"stream": True} if on_text else {}),
    }, timeout=25, on_text=on_text)
    try:
        return json.loads(value["choices"][0]["message"]["content"])
    except (TypeError, KeyError, IndexError, ValueError):
        raise StudioError("Live couldn’t plan that request. No action taken.") from None


WIDGET_PROMPT = """Design a read-only widget. Return only JSON with title (short name), blocks (ordered list of 1-5 unique strings), unit (Auto, °C or °F), city (empty for current location or exact city words in user request).
If no units are specified, use Auto. Use ONLY these block names:
Weather: current conditions, high, low and feels like
Hourly: next five hours of weather and rain probability
Calendar: upcoming events
Clock: current local date and time on this Mac
CPU, Memory, GPU, Disk: one Mac usage metric each
Processes: top three processes by CPU
For a weather widget normally use Weather and Hourly. Compact weather uses just Weather. Use Clock only when explicitly requested. If revising a previous layout, keep other blocks and settings unchanged. For other read-only data, suggest one short English API directory keyword as {"blocks":[],"search":"sports"}. Never include personal details or addresses. Return {"blocks":[]} for writes, URLs, scripts or actions. Do not invent data. Answer in the user's language except for block names.
Example: "morning briefing with current weather in Celsius and meetings" -> {"title":"Morning briefing","blocks":["Weather","Calendar"],"unit":"°C","city":""}
Example: "show me RAM and GPU" -> {"title":"Mac load","blocks":["Memory","GPU"],"unit":"Auto","city":""}"""


def widget_plan(cmd):
    previous = cmd.get("previous")
    if not previous:
        return propose_live(WIDGET_PROMPT, json.dumps(cmd["request"], ensure_ascii=False))
    # A small model is more reliable at edits if it can't silently drop other sections.
    patch = propose_live("""Edit the supplied widget by returning ONLY a JSON change set.
Allowed blocks: Clock (local time), Weather (current), Hourly (forecast), Calendar (meetings), CPU, Memory (RAM), GPU, Disk, Processes.
Use add and remove arrays. Only specify blocks explicitly changed. Return {} if unsupported.
Example: replace calendar with CPU and RAM -> {"remove":["Calendar"],"add":["CPU","Memory"]}
Example: also show next five hours and use Fahrenheit -> {"add":["Hourly"],"unit":"°F"}
Example: switch to Paris weather -> {"city":"Paris","add":["Weather"]}
Use city="" for current location. Unit values: Auto, °C, °F.""", json.dumps(cmd, ensure_ascii=False))
    if not isinstance(patch, dict) or not isinstance(previous, dict):
        return {"blocks":[]}
    blocks = [b for b in previous["blocks"] if b not in patch.get("remove", [])]
    for block in patch.get("add", []):
        if block not in blocks:
            blocks.append(block)
    updated = dict(previous, blocks=blocks)
    for key in ("city", "unit"):
        if key in patch:
            updated[key] = patch[key]
    return updated if updated != previous else {"blocks":[]}


def voice_answer(text, personality=""):
    value = local_completion(
        {
            "model": CHAT,
            "messages": [
                {
                    "role": "system",
                    "content": personality + "\nAnswer briefly in the "
                    "speaker's language, in plain text for speech. For requests that require "
                    "changing the computer, say you need a direct supported Mac command or "
                    "ask one short clarifying question. Never claim you performed an action.",
                },
                {"role": "user", "content": text[:1000]},
            ],
            "max_tokens": 72,
            "chat_template_kwargs": {"enable_thinking": False},
            "temperature": 0.2,
        },
        timeout=20,
    )["choices"][0]["message"]["content"]
    if not isinstance(value, str) or not value.strip():
        raise StudioError("The voice assistant returned an empty answer.")
    # Only native actions can issue a receipt. A language model has no evidence
    # that an operation happened, even when its response sounds confident.
    if re.search(r"\b(?:I(?:'ve| have)? (?:just )?|^)(?:closed|disliked|opened|clicked|pressed)\b"
                 r"|\b(?:tab|video|calculator) (?:is |was |has been )?(?:closed|opened|disliked)\b"
                 r"|\b(?:я )?(?:закрыл[аи]?|открыл[аи]?|поставил[аи]? дизлайк)\b", value.strip(), re.I):
        raise StudioError("No action verified. Name the app and control to use.")
    return value.strip()


def warm_kokoro():
    try:
        policy = request("/api/settings/multi-model", owner=True, timeout=4)
        if policy.get("mode") not in ("fit", "always"):
            return
        request(
            "/api/inference/load",
            {"model_path": KOKORO, "gguf_variant": "Q8_0", "alongside": True},
            owner=True,
            timeout=35,
        )
    except (StudioError, OSError, ValueError):
        pass  # macOS speech covers cold or unavailable Studio models.
    finally:
        VOICE_LOAD.release()


def kokoro_speech(text):
    loaded = request("/api/inference/loaded-models", owner=True, timeout=2)
    if not any(row.get("id") == KOKORO for row in loaded["data"]):
        if VOICE_LOAD.acquire(blocking=False):
            threading.Thread(target=warm_kokoro, daemon=True).start()
        return None
    audio = request(
        "/v1/audio/speech",
        {"model": KOKORO, "input": text[:300], "response_format": "wav", "voice": "af_heart"},
        owner=True,
        raw=True,
        timeout=4,
    )
    if not audio.startswith(b"RIFF") or audio[8:12] != b"WAVE" or len(audio) > 2 * 1024 * 1024:
        raise StudioError("Studio returned invalid voice audio.")
    return base64.b64encode(audio).decode("ascii")


def pcm_wav(pcm):
    with io.BytesIO() as dest:
        with wave.open(dest, "wb") as out:
            out.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
            out.writeframes(pcm)
        return dest.getvalue()


ASR_LOCALES = {"en": "en-US", "ru": "ru-RU"}
ASR_TAG = re.compile(r"<([a-z]{2,3})[-_]([A-Z]{2,4})>")


def language_scores(phrases):
    helper = HERE.parents[1] / "MacOS/whisperpunk-actions"
    if not helper.exists():
        helper = HERE.parent / "src-tauri/binaries/whisperpunk-actions-aarch64-apple-darwin"
    try:
        result = subprocess.run(
            [str(helper)], input=json.dumps({"kind": "speech_languages", "phrases": phrases}),
            capture_output=True, text=True, check=True, timeout=3,
        )
        scores = json.loads(result.stdout)["scores"]
        if len(scores) != len(phrases):
            raise ValueError("Missing scores")
        return scores
    except (OSError, subprocess.SubprocessError, ValueError, KeyError) as exc:
        raise StudioError("The on-device dictation language check is unavailable.") from exc


def speech_candidate(result, allowed):
    """Return cleaned text and whether its language is supported, ambiguous or foreign."""
    raw = (result.get("text") or "").strip()
    labels = {tag[0] for tag in ASR_TAG.findall(raw)}
    reported = (result.get("language") or "").lower().replace("_", "-").split("-")[0]
    if reported and reported != "auto":
        labels.add(reported)
    text = ASR_TAG.sub(" ", raw.replace("<unk>", ""))
    text = re.sub(r" {2,}", " ", text).strip()
    if labels - allowed:
        return text, "foreign"
    if not text:
        return "", "empty"

    groups = {}
    for word in re.findall(r"[^\W\d_]+", unicodedata.normalize("NFC", text)):
        if re.fullmatch("[А-Яа-яЁё]+", word):
            lang = "ru"
        elif all("LATIN" in unicodedata.name(char, "") for char in word):
            lang = "en"
        else:
            return text, "foreign"
        if lang not in allowed:
            return text, "foreign"
        groups.setdefault(lang, []).append(word)
    if not groups:
        return (text, "accepted") if any(c.isdigit() for c in text) else ("", "empty")

    # Check languages independently so an English technical term inside Russian
    # dictation doesn't flip the language of the entire sentence.
    phrases = [" ".join(words) for words in groups.values()]
    uncertain = []
    for (lang, words), scores in zip(groups.items(), language_scores(phrases)):
        best = max(scores, key=scores.get, default=None)
        if best == lang:
            continue
        # Short words and identifiers rarely give a text classifier enough
        # context. Confirm them against a locale-constrained audio decode.
        if len(words) < 4 or max(scores.values(), default=0) < .90:
            # A borrowed term inside a recognized sentence is common (e.g.
            # "проверь git status"). Keep that term alongside its context.
            uncertain.append(len(words))
            continue
        return text, "foreign"
    if uncertain and (len(uncertain) == len(groups) or max(uncertain) > 2):
        return text, "ambiguous"
    return text, "accepted"


def transcribe(pcm, language, server=None):
    allowed = set(ASR_LOCALES) if language == "en_ru" else {language}
    if not allowed <= ASR_LOCALES.keys():
        raise StudioError("Choose English, Russian, or English + Russian.")
    body = None if server else {
        "model": ASR,
        "engine": "audiocpp",
        "audio": base64.b64encode(pcm_wav(pcm)).decode(),
    }

    def decode(locale=None):
        if server:
            try:
                result = speech_server.decode(CLIENT, server, pcm_wav(pcm), locale)
            except (OSError, ValueError) as exc:
                raise StudioError("Check the local speech server and model in speech-server.json.") from exc
        else:
            params = dict(body, language=ASR_LOCALES[locale]) if locale else body
            result = request("/api/inference/audio/transcribe", params, owner=True, timeout=55)
        return speech_candidate(result, {locale} if locale else allowed)

    if language != "en_ru":
        text, verdict = decode(language)
        return None if verdict == "foreign" else text

    text, verdict = decode()
    if verdict in ("accepted", "empty"):
        return text
    expected = "ru" if re.search("[А-Яа-яЁё]", text) else "en"
    def words_key(value):
        return "".join(ch for ch in value.casefold() if ch.isalnum())
    recovered = []
    for locale in (expected, "en" if expected == "ru" else "ru"):
        candidate, status = decode(locale)
        if verdict == "ambiguous" and status in ("accepted", "ambiguous") and words_key(candidate) == words_key(text):
            return text
        if status == "accepted":
            recovered.append(candidate)
    # With no acoustic confidence from Studio, two incompatible guesses are
    # evidence to abstain. Never select a guess just because its hint was echoed.
    return recovered[0] if len(recovered) == 1 else None


def wav_pcm(path):
    with wave.open(str(path), "rb") as source:
        if (source.getframerate(), source.getnchannels(), source.getsampwidth()) != (
            16000,
            1,
            2,
        ):
            raise ValueError("Expected 16 kHz mono PCM.")
        return source.readframes(source.getnframes())


class Speech:
    def __init__(self, server=None):
        self.server = server
        self.reset()

    def reset(self):
        self.pending = bytearray()
        self.previous_pcm = bytearray()
        self.committed = []
        self.rejected = False
        self.draft = ""
        self.decoded = 0
        self.language = "en_ru"

    def handle(self, cmd):
        op = cmd.get("op")
        if op in ("begin", "reset"):
            self.reset()
            self.language = cmd.get("language", "en_ru")
            return {}
        if op is None and not cmd.get("path"):
            if self.server:
                return {"ready": True, "streaming": True}
            request(
                "/api/inference/audio/stt/load",
                {"model": ASR, "engine": "audiocpp"},
                owner=True,
                timeout=55,
            )
            return {"ready": True, "streaming": True}
        pcm = wav_pcm(cmd["path"])
        if op is None:
            text = transcribe(pcm, cmd.get("language", "en_ru"), self.server)
            if text is None:
                raise StudioError("Could not recognize the selected language. Please try again.")
            return {"text": text}
        if op not in ("feed", "finish"):
            raise ValueError("Unknown speech operation.")
        self.pending.extend(pcm)
        calls = 0
        # Studio's public STT route consumes WAV files. Commit at a quiet boundary
        # so previews of a long take transcribe only its uncommitted phrase.
        if len(self.pending) >= 16000 * 2 * 8:
            samples = array.array("h", self.pending)
            # Prefer a phrase boundary. Continuous speech gets a bounded window,
            # split at the quietest short interval so the final request stays small.
            ends = range(len(samples), max(16000, len(samples) - 64000), -1280)
            cut = next(
                (end for end in ends if max(map(abs, samples[end - 2560 : end])) < 200),
                0,
            )
            if not cut and len(samples) >= 18 * 16000:
                cut = min(
                    ends, key=lambda end: sum(abs(v) for v in samples[end - 640 : end])
                )
            if cut:
                size = 2 * cut
                phrase = (
                    self.draft
                    if size == self.decoded
                    else transcribe(self.pending[:size], self.language, self.server)
                )
                calls += int(size != self.decoded)
                if phrase is None:
                    self.rejected = True
                elif phrase:
                    self.committed.append(phrase)
                self.previous_pcm.extend(self.pending[:size])
                del self.pending[:size]
                self.draft = ""
                self.decoded = 0
        if self.pending and len(self.pending) != self.decoded:
            self.draft = transcribe(self.pending, self.language, self.server)
            self.decoded = len(self.pending)
            calls += 1
        if op == "finish" and (self.rejected or self.draft is None):
            # A fragment at a streaming boundary can be ambiguous even when
            # the whole utterance is clear. Retry only a split recording.
            full = transcribe(self.previous_pcm + self.pending, self.language, self.server) if self.previous_pcm and (
                self.pending or self.committed
            ) else None
            self.reset()
            if full:
                return {"text": full, "decode_passes": calls + 1, "streaming": True}
            raise StudioError("Could not recognize the selected language. Please try again.")
        value = {
            "text": " ".join([*self.committed, self.draft or ""]).strip(),
            "decode_passes": calls,
            "streaming": True,
        }
        if op == "finish":
            self.reset()
        return value


def main():
    mode = sys.argv[1]
    speech = None
    for line in sys.stdin:
        try:
            cmd = json.loads(line)
            if mode == "speech":
                if speech is None:
                    try:
                        speech = Speech(speech_server.load(Path(sys.argv[2])) if len(sys.argv) > 2 else None)
                    except (OSError, KeyError, AttributeError, TypeError, ValueError) as exc:
                        raise StudioError("Check endpoint and model in speech-server.json.") from exc
                result = speech.handle(cmd)
            elif mode == "cleanup":
                result = {"text": cleanup_text(cmd["text"],cmd.get("style"))}
            elif mode == "warm_live":
                warm_live()
                result = {"ready": True}
            elif mode == "widget":
                result = widget_plan(cmd)
            elif mode == "live_resolve":
                import live_planner
                result = live_planner.resolve(cmd, propose_live)
            elif mode == "live_plan":
                import live_planner
                def announce(bundle):
                    print(json.dumps({"checkpoint": {"focus": bundle}}), flush=True)
                result = live_planner.stream_plan(cmd, propose_live, announce)
                # The streaming Rust caller closes this one-shot worker after its final reply.
                print(json.dumps(result, allow_nan=False), flush=True)
                return
            elif mode == "voice_answer":
                result = {"text": voice_answer(cmd["text"], cmd.get("personality", ""))}
            elif mode == "speak":
                result = {"wav": kokoro_speech(cmd["text"])}
            else:
                raise ValueError("Unknown Studio operation.")
            print(json.dumps(result, allow_nan=False), flush=True)
        except (
            ValueError,
            KeyError,
            IndexError,
            TypeError,
            OSError,
            RuntimeError,
        ) as exc:
            print(json.dumps({"error": str(exc)[:550]}), flush=True)


if __name__ == "__main__":
    main()
