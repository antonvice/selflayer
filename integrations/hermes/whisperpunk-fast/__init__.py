"""Local Telegram fast turns. Tool calls, attachments and ambiguous requests stay with Hermes."""

from decimal import Decimal, localcontext
from fractions import Fraction
import json
import logging
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import threading
import time
import uuid

log = logging.getLogger(__name__)
SYSTEM = "Answer the user's standalone question accurately and briefly, in their language."
LOCAL = {"http://127.0.0.1:8888/v1", "http://localhost:8888/v1", "http://[::1]:8888/v1"}
BRIDGE_MODELS = ("unsloth/Qwen3.5-4B-GGUF", "qwen3.5:4b")
_WARM_LOCK = threading.Lock()
NUMBER = r"([+-]?\d{1,12}(?:[.,]\d{1,6})?)"
MATH = re.compile(
    rf"(?:(?:what(?: is|'s|’s)|calculate|compute|сколько(?: будет)?|посчитай)\s+)?"
    rf"{NUMBER}\s*([+×x*÷/−-])\s*{NUMBER}"
    r"(?:[?.!]?\s*(?:reply with (?:just|only) the (?:number|answer)|just the (?:number|answer)|только (?:число|ответ)))?[?!. ]*",
    re.I,
)
CONCEPT = re.compile(
    r"(?:explain|define|what (?:is|are)|how does|объясни|что такое|как работает)\s+"
    r"(?:an? |the )?(?:binary search|recursion|a hash ?map|hash ?maps?|a stack|stacks?|queues?|"
    r"merge sort|quick ?sort|dynamic programming|big o(?: notation)?|binary trees?|"
    r"photosynthesis|gravity|бинарный поиск|двоичный поиск|рекурсия|рекурсию|хеш[- ]таблица|"
    r"динамическое программирование|фотосинтез|гравитация)"
    r"(?: work)?(?:\s+(?:in one sentence|briefly|простыми словами|одним предложением))?[?.! ]*", re.I,
)
TRANSLATE = re.compile(r'(?:translate|переведи)\s+["«“][^"«»“”\n]{1,180}["»”]\s+(?:to|into|на)\s+'
                       r'(?:english|russian|spanish|french|german|русский|английский)[?.! ]*', re.I)
NEEDS_CONTEXT = re.compile(
    r"\b(?:my|our|this|that|above|earlier|current|today|latest|search|find|lookup|look up|"
    r"browse|open|run|execute|send|schedule|remind|check|read|write to|delete|install|"
    r"it|its|these|those|them|their|this week|newest|screens?|screenshots?|attachments?|previous|"
    r"это|этот|этого|эту|его|её|них|выше|ранее|экран\w*|скриншот\w*|вложени\w*|"
    r"time|date|now|tomorrow|yesterday|prices?|weather|files?|mail|tabs?|calendar|repo|tools?|remember|"
    r"мо[йяиеё]|найди|открой|сегодня|сейчас|завтра|вчера|врем\w*|дат[ауые]|"
    r"почт\w*|файл\w*|погод\w*|запусти|отправь|напомни|проверь|прочитай|удали)\b|https?://|[/\\@]|\n", re.I,
)
PRIOR_RULE = re.compile(
    r"\b(?:from now on|always|for the rest|in (?:hex|binary|base)|modulo|modular arithmetic|"
    r"until i say|when i ask|всегда|впредь|по модулю|системе счисления)\b", re.I)
QUICK = re.compile(r"(?:quick|коротко):\s*",re.I)

# ASR and Telegram users often spell out the two operands or the operator.
NUMBER_WORDS = {
    **dict(zip("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split(), range(20))),
    **dict(zip("ноль один два три четыре пять шесть семь восемь девять десять одиннадцать двенадцать тринадцать четырнадцать пятнадцать шестнадцать семнадцать восемнадцать девятнадцать".split(), range(20))),
    "одна":1, "две":2,
    **dict(zip("twenty thirty forty fifty sixty seventy eighty ninety".split(), range(20,100,10))),
    **dict(zip("двадцать тридцать сорок пятьдесят шестьдесят семьдесят восемьдесят девяносто".split(), range(20,100,10))),
}
ONES = [word for word,n in NUMBER_WORDS.items() if 0<n<10]
TENS = [word for word,n in NUMBER_WORDS.items() if n>=20]
PAIR = re.compile(r"\b("+"|".join(TENS)+r")[ -]("+"|".join(ONES)+r")\b",re.I)
SINGLE = re.compile(r"\b("+"|".join(NUMBER_WORDS)+r")\b",re.I)
OPERATORS = {
    "times":"×","multiplied by":"×","умножить на":"×","умножь на":"×",
    "divided by":"/","делить на":"/","разделить на":"/",
    "plus":"+","плюс":"+","minus":"-","минус":"-",
}
SPOKEN_OPERATOR = re.compile(r"\b("+"|".join(OPERATORS)+r")\b",re.I)


def spoken_expression(text):
    value=PAIR.sub(lambda m:str(NUMBER_WORDS[m[1].lower()]+NUMBER_WORDS[m[2].lower()]),text)
    value=SINGLE.sub(lambda m:str(NUMBER_WORDS[m[0].lower()]),value)
    return SPOKEN_OPERATOR.sub(lambda m:OPERATORS[m[0].lower()],value)


def arithmetic(text):
    match = MATH.fullmatch(text) or MATH.fullmatch(spoken_expression(text))
    if not match:
        return None
    a, op, b = match.groups()
    if "," in a + b and not re.match(r"(?:сколько|посчитай)\b", text, re.I):
        return None  # A comma may be an English thousands separator.
    left = Fraction(a.replace(",", "."))
    right = Fraction(b.replace(",", "."))
    if op in ("/", "÷") and not right:
        return None
    if op == "+":
        result = left + right
    elif op in ("-", "−"):
        result = left - right
    elif op in ("/", "÷"):
        result = left / right
    else:
        result = left * right
    if result.denominator == 1:
        return str(result.numerator)
    divisor = result.denominator
    for factor in (2, 5):
        while divisor % factor == 0:
            divisor //= factor
    if divisor != 1:
        return f"{result.numerator}/{result.denominator}"
    with localcontext() as precision:
        precision.prec = 80
        return format(Decimal(result.numerator) / Decimal(result.denominator), "f")


def standalone(text):
    prefix = QUICK.match(text)
    body = text[prefix.end():].strip() if prefix else text
    if CONCEPT.fullmatch(body) or TRANSLATE.fullmatch(body):
        return body
    if prefix and body and not NEEDS_CONTEXT.search(body) and not PRIOR_RULE.search(body):
        return body
    return None


def local_telegram(platform="", provider="", base_url="", api_mode="", **_):
    # Hermes resolves the named Unsloth provider to "custom" at runtime.
    return (platform == "telegram" and provider in ("unsloth", "custom")
            and (base_url or "").rstrip("/") in LOCAL and api_mode == "chat_completions")


def route(request, **context):
    if (not local_telegram(**context) or request.get("tool_choice", "auto") not in ("auto", None, "none")
            or request.get("response_format")):
        return None
    messages = request.get("messages") or []
    if not messages or messages[-1].get("role") != "user":
        return None
    text = messages[-1].get("content")
    if not isinstance(text, str) or len(text) > 350:
        return None
    text = text.strip()
    explicit=QUICK.match(text)
    result = arithmetic(text[explicit.end():].strip() if explicit else text)
    if result is not None or explicit:
        if any(m.get("role") == "user" and isinstance(m.get("content"), str)
               and PRIOR_RULE.search(m["content"]) for m in messages[:-1]):
            return None
    if result is not None:
        return "arithmetic", result
    plain = standalone(text)
    if not plain:
        return None
    if explicit:
        # An explicitly standalone question can follow a tool turn in the same Telegram chat.
        return "direct",plain
    # For ordinary explanations, preserve the surrounding conversation whenever it carries context.
    for earlier in messages[:-1]:
        role, content = earlier.get("role"), earlier.get("content")
        if role == "system":
            continue
        if role not in ("assistant", "user") or not isinstance(content, str) or earlier.get("tool_calls"):
            return None
        if role == "user" and (len(content) > 350 or (arithmetic(content.strip()) is None and not standalone(content.strip()))):
            return None
    return "direct", plain


def rewrite(*, request, **context):
    selection = route(request, **context)
    if not selection:
        # Hermes owns the tool loop. Keep its schemas and history, disable Studio's own tools.
        if (local_telegram(**context)
                and request.get("model") not in BRIDGE_MODELS
                and (request.get("model") or "").endswith("-GGUF") and request.get("tools")):
            body = dict(request.get("extra_body") or {})
            body.update(enabled_tools=[], chat_template_kwargs={**(body.get("chat_template_kwargs") or {}), "enable_thinking": False})
            return {"request": dict(request, extra_body=body, reasoning_effort="none"),
                    "source": "whisperpunk-fast", "reason": "local-tools"}
        return None
    kind, value = selection
    log.info("Selflayer Telegram route=%s", kind)
    question = request["messages"][-1]["content"] if kind == "arithmetic" else value
    compact = {k: v for k, v in request.items()
               if k not in ("tools", "tool_choice", "parallel_tool_calls", "functions", "function_call")}
    # Preserve Hermes's active personality for direct local answers if the Mac bridge is offline.
    prompt = SYSTEM
    if kind == "direct":
        original = next((m.get("content") for m in request["messages"] if m.get("role") == "system"), None)
        if isinstance(original, str) and original.strip():
            if original.startswith("## Response instructions\n"):
                voice = original.split("\n\n---\n\n", 1)[0].split("\n# Finishing the job", 1)[0]
            else:
                # A plain Markdown profile has no delimiter. Keep only the actual profile
                # when Hermes included it, so tool and runtime instructions stay out.
                home = Path(os.environ.get("HERMES_HOME") or Path.home() / ".hermes")
                try:
                    voice = (home / "SOUL.md").read_text().strip()
                except (OSError, UnicodeError):
                    voice = ""
                if voice not in original or voice.lstrip().startswith(("{", "# Hermes Agent Persona")):
                    voice = ""
            if voice:
                prompt += "\n" + voice
    compact["messages"] = [{"role": "system", "content": prompt}, {"role": "user", "content": question}]
    body = dict(compact.get("extra_body") or {})
    body.update(enabled_tools=[], chat_template_kwargs={**(body.get("chat_template_kwargs") or {}), "enable_thinking": False})
    compact["extra_body"] = body
    compact["reasoning_effort"] = "none"
    cap = "max_completion_tokens" if "max_completion_tokens" in compact else "max_tokens"
    compact[cap] = min(compact.get(cap) or 192, 192)
    return {"request": compact, "source": "whisperpunk-fast", "reason": kind}


def prepare_model(model):
    helper = Path("/Applications/Selflayer.app/Contents/Resources/setup/setup_studio.py")
    if helper.is_file():
        with _WARM_LOCK:
            subprocess.run([sys.executable, "-I", "-B", str(helper), "--warm", model],
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           timeout=150, check=True)


def bridge(question, address=None):
    """A missing or disabled Selflayer leaves the configured compact provider in place."""
    address = address or Path.home() / "Library/Application Support/com.antonvice.murmur/EngineBridge/quick.sock"
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(1)
        try:
            sock.connect(str(address))
        except OSError:
            return None
        deadline = time.monotonic() + 34
        data = bytearray()
        try:
            sock.sendall(json.dumps({"version": 1, "question": question}).encode())
            sock.shutdown(socket.SHUT_WR)
            while len(data) < 16384:
                sock.settimeout(max(.01, deadline - time.monotonic()))
                chunk = sock.recv(min(4096, 16384-len(data)))
                if not chunk:
                    break
                data.extend(chunk)
            if len(data) >= 16384:
                raise ValueError("Oversized reply")
            value = json.loads(data)
            if not isinstance(value, dict) or value.get("version") != 1:
                raise ValueError("Unknown bridge response")
            if value.get("error") in ("disabled", "unavailable"):
                return None
            if value.get("error"):
                return {"error": value["error"]}
            if (value.get("model") not in BRIDGE_MODELS or not isinstance(value.get("text"), str)
                    or not value["text"].strip() or len(value["text"]) > 4096):
                raise ValueError("Invalid answer")
            return value
        except (OSError, ValueError):
            # The app already accepted this turn. Avoid starting a second inference after a timeout.
            return {"error": "interrupted"}


def completion(model, text, usage=None, finish="stop"):
    from openai.types.chat import ChatCompletion
    usage = usage if isinstance(usage, dict) else {}
    tokens = {k: usage.get(k, 0) if type(usage.get(k)) is int and usage[k] >= 0 else 0
              for k in ("prompt_tokens", "completion_tokens", "total_tokens")}
    return ChatCompletion(
        id="whisperpunk-" + uuid.uuid4().hex, object="chat.completion", created=int(time.time()),
        model=model, choices=[{"index": 0, "finish_reason": "length" if finish == "length" else "stop",
            "message": {"role": "assistant", "content": text}}], usage=tokens,
    )


def execute(*, request, original_request, next_call, **context):
    selection = route(original_request, **context)
    if selection and request["messages"][0].get("content", "").split("\n", 1)[0] == SYSTEM:
        kind, value = selection
        if kind == "arithmetic":
            return completion("whisperpunk-calculator", value)
        # The Selflayer socket only serves stock Qwen, even if Hermes selected a different 4B.
        result = bridge(value) if request.get("model") in BRIDGE_MODELS else None
        if result:
            if "error" in result:
                reason=result["error"]
                if re.search(r"[А-Яа-яЁё]", value):
                    message={"busy":"Selflayer занят диктовкой или локальным ответом. Повторите через несколько секунд.",
                             "pressure":"Mac сообщает о нехватке памяти или перегреве. Попробуйте чуть позже."}.get(
                                 reason,"Локальный ответ Selflayer прерван. Попробуйте ещё раз.")
                else:
                    message={"busy":"Selflayer is busy with dictation or another local reply. Try again in a moment.",
                             "pressure":"Your Mac is reporting memory or thermal pressure. Try again in a moment."}.get(
                                 reason,"Selflayer’s local reply was interrupted. Please try again.")
                return completion("whisperpunk-status", message)
            log.info("Selflayer Telegram route=compact-4b")
            return completion(result["model"], result["text"], result.get("usage"), result.get("finish"))
    if (local_telegram(**context) and request.get("model")
            and int(context.get("api_call_count") or 0) <= 1):
        try:
            prepare_model(request["model"])
        except (OSError, subprocess.SubprocessError) as exc:
            log.info("Studio preparation deferred to provider (%s)", type(exc).__name__)
    return next_call()


def register(ctx):
    ctx.register_middleware("llm_request", rewrite)
    ctx.register_middleware("llm_execution", execute)
