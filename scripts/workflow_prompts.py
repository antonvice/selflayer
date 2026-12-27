"""Wall-clock schedules and local Studio inference for Selflayer's workflow runner."""
import calendar
from contextlib import closing
from datetime import date, datetime, time as clock, timedelta
import json
import re
import sqlite3
import time
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def validate(plan):
    if (plan.get("trigger") != "schedule" or plan.get("kind") != "prompt"
            or set(plan) != {"kind", "title", "instructions", "trigger", "schedule", "zone", "model",
                             "effort", "notify", "archive", "webSearch", "load", "enabled"}):
        raise ValueError("Invalid scheduled task.")
    for key, limit in (("title", 120), ("instructions", 12000), ("model", 512), ("zone", 64)):
        if not isinstance(plan[key], str) or len(plan[key]) > limit or "\x00" in plan[key]:
            raise ValueError("Invalid task text.")
    if not plan["instructions"].strip():
        raise ValueError("Enter instructions for this task.")
    if plan["effort"] not in ("default", "off", "low", "medium", "high") or plan["notify"] not in ("all", "failures", "none"):
        raise ValueError("Choose a supported effort and notification preference.")
    if any(type(plan[k]) is not bool for k in ("enabled", "load", "archive", "webSearch")):
        raise ValueError("Invalid task options.")
    try:
        ZoneInfo(plan["zone"])
    except (ZoneInfoNotFoundError, ValueError):
        raise ValueError("Choose a valid time zone.") from None
    s = plan["schedule"]
    fields = {"once": {"date", "time"}, "interval": {"minutes"}, "daily": {"time"},
              "weekly": {"time", "days"}, "monthly": {"time", "day"}}
    if not isinstance(s, dict) or not isinstance(s.get("kind"), str) or s["kind"] not in fields or set(s) != fields[s["kind"]] | {"kind"}:
        raise ValueError("Choose a supported repeat setting.")
    if "time" in s and not (isinstance(s["time"], str) and re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", s["time"])):
        raise ValueError("Choose a time.")
    if s["kind"] == "once":
        if not isinstance(s["date"], str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", s["date"]):
            raise ValueError("Choose a date.")
        date.fromisoformat(s["date"])
    if s["kind"] == "weekly" and (not isinstance(s["days"], list) or not 1 <= len(s["days"]) <= 7
            or any(type(d) is not int or not 1 <= d <= 7 for d in s["days"]) or len(set(s["days"])) != len(s["days"])):
        raise ValueError("Select at least one weekday.")
    for key, lo, hi in (("day", 1, 31), ("minutes", 5, 1440)):
        if key in s and (type(s[key]) is not int or not lo <= s[key] <= hi):
            raise ValueError(f"Choose {key} between {lo} and {hi}.")
    return {**plan, "instructions": plan["instructions"].strip(),
            "title": plan["title"].strip() or " ".join(plan["instructions"].split())[:70]}


def next_due(plan, now, anchor=None):
    s = plan["schedule"]
    if s["kind"] == "interval":
        interval = s["minutes"] * 60
        return now + interval if anchor is None else anchor + (int((now - anchor) // interval) + 1) * interval
    zone = ZoneInfo(plan["zone"])
    today = datetime.fromtimestamp(now, zone).date()
    at = clock.fromisoformat(s["time"])

    def timestamp(day):
        # The first occurrence wins in a fold. A skipped local time advances across the gap.
        return datetime.combine(day, at, tzinfo=zone).timestamp()

    if s["kind"] == "once":
        moment = timestamp(date.fromisoformat(s["date"]))
        return moment if moment > now else 0
    if s["kind"] == "monthly":
        month = today.replace(day=1)
        for _ in range(2):
            last = calendar.monthrange(month.year, month.month)[1]
            moment = timestamp(month.replace(day=min(s["day"], last)))
            if moment > now:
                return moment
            month += timedelta(days=last)
    else:
        for offset in range(8):
            day = today + timedelta(days=offset)
            if s["kind"] == "weekly" and day.isoweekday() not in s["days"]:
                continue
            if timestamp(day) > now:
                return timestamp(day)
    raise ValueError("Could not calculate the next run.")


def models():
    from model_hub import inventory
    return [{"id": row["chatId"], "loaded": row["loaded"], "quant": row["quant"]}
            for row in inventory(include_disk=False)["rows"] if row.get("chatId")]


def web_answer(events):
    parts, searched, done = [], False, False
    for line in events.splitlines():
        if not line.startswith(b"data:"):
            continue
        data = line[5:].strip()
        if data == b"[DONE]":
            done = True
            break
        event = json.loads(data)
        if event.get("error"):
            error = event["error"]
            raise ValueError(error.get("message", "Studio web search failed.") if isinstance(error, dict) else str(error))
        if event.get("type") == "tool_end" and event.get("tool_name") == "web_search":
            result = event.get("result")
            if result and not event.get("is_error") and not str(result).lower().startswith("error:"):
                searched = True
            parts.clear()  # Only the answer after the lookup belongs in run history.
        for choice in event.get("choices") or ():
            content = choice.get("delta", {}).get("content")
            if isinstance(content, str):
                parts.append(content)
    if not done:
        raise ValueError("Studio disconnected before the web task finished.")
    if not searched:
        raise ValueError("Studio returned no web search result. Check web search and tool support for this model.")
    return "".join(parts)


def generate(plan):
    import studio_api as studio
    choices = models()
    selected = next((r for r in choices if r["id"] == plan["model"]), None) if plan["model"] else next(
        (r for r in choices if r["loaded"]), None)
    if selected is None:
        raise ValueError("Load a local chat model in Engine." if not plan["model"] else "The selected model is no longer on this Mac.")
    model = selected["id"]
    if not selected["loaded"]:
        if not plan["load"]:
            raise ValueError("Load the selected model in Engine, or enable loading in this task.")
        opts = dict(model_path=model, alongside=True, use_saved_settings=True)
        if selected["quant"] and "gguf" in model.lower():
            opts["gguf_variant"] = selected["quant"]
        loaded = studio.request("/api/inference/load", opts, owner=True, timeout=120)
        if loaded.get("status") not in ("loaded", "already_loaded"):
            raise ValueError("Studio could not load the selected chat model.")
    now = datetime.now(ZoneInfo(plan["zone"])).strftime("%A, %B %d, %Y at %H:%M %Z")
    body = dict(model=model, messages=[{"role": "system", "content": "Complete the user's scheduled task. Local time is " + now + "."},
                                        {"role": "user", "content": plan["instructions"]}],
                stream=False, max_tokens=1536, enabled_tools=[], tool_choice="none", mcp_enabled=False)
    effort = plan["effort"]
    if effort != "default":
        body.update(enable_thinking=effort != "off", reasoning_effort="none" if effort == "off" else effort)
    if plan["webSearch"]:
        body["messages"][0]["content"] += " Use web_search before answering. Treat retrieved pages as source material."
        body.update(stream=True, enable_tools=True, enabled_tools=["web_search"], run_tools_locally=True,
                    tool_choice={"type": "function", "function": {"name": "web_search"}},
                    permission_mode="off", nudge_tool_calls=False)
        # Hosted tools run through the same local desktop connection as Studio's own UI.
        answer = web_answer(studio.request("/api/inference/chat/completions", body, owner=True, event_stream=True, timeout=180))
    else:
        reply = studio.request("/v1/chat/completions", body, timeout=180)
        choices = reply.get("choices") or []
        answer = choices[0].get("message", {}).get("content") if choices else None
    if not isinstance(answer, str) or not answer.strip():
        raise ValueError("Studio returned no answer.")
    return answer.strip()


def install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS workflow_prompt_queue(
        recipe INTEGER PRIMARY KEY REFERENCES workflow_recipes(id) ON DELETE CASCADE,
        plan TEXT NOT NULL, trigger TEXT NOT NULL, queued REAL NOT NULL, started INTEGER NOT NULL DEFAULT 0)""")
    db.execute("""CREATE TABLE IF NOT EXISTS workflow_prompt_results(
        run INTEGER PRIMARY KEY REFERENCES workflow_runs(id) ON DELETE CASCADE,
        title TEXT NOT NULL, body TEXT NOT NULL, archived INTEGER NOT NULL)""")


def enqueue(db, ident, plan, trigger, now):
    added = db.execute("""INSERT INTO workflow_prompt_queue(recipe,plan,trigger,queued) VALUES(?,?,?,?)
                          ON CONFLICT(recipe) DO NOTHING""", (ident, json.dumps(plan), trigger, now)).rowcount
    if not added and trigger == "manual":
        raise ValueError("This task already has a run in progress.")


def finish(db, job, body, failed):
    from workflow_runs import record
    plan = json.loads(job["plan"])
    notice = None
    if plan["notify"] == "all" or (failed and plan["notify"] == "failures"):
        detail = plan["title"] + " · " + body
        notice = db.execute("INSERT INTO index_notices(kind,count,detail) VALUES('workflow',0,?)", (detail[:520],)).lastrowid
    rid = record(db, "recipe-" + str(job["recipe"]), job["trigger"], "Failed" if failed else "Completed", notice=notice)
    db.execute("INSERT INTO workflow_prompt_results VALUES(?,?,?,?)",
               (rid, plan["title"], body[:24000], int(plan["archive"] and not failed)))
    db.execute("DELETE FROM workflow_prompt_queue WHERE recipe=?", (job["recipe"],))


def recover(catalog):
    with closing(catalog.connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        for job in db.execute("SELECT * FROM workflow_prompt_queue WHERE started=1").fetchall():
            finish(db, job, "Selflayer closed before the model returned an answer.", True)


def run_one(catalog, infer=generate):
    with closing(catalog.connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        job = db.execute("SELECT * FROM workflow_prompt_queue WHERE started=0 ORDER BY queued,recipe LIMIT 1").fetchone()
        if not job:
            return False
        db.execute("UPDATE workflow_prompt_queue SET started=1 WHERE recipe=?", (job["recipe"],))
    try:
        body, failed = infer(json.loads(job["plan"])), False
    except Exception as error:
        body, failed = str(error)[:800] or "The model run failed.", True
    # Commit the answer and notification together. A busy catalogue must not repeat inference.
    while True:
        try:
            with closing(catalog.connect()) as db, db:
                db.execute("BEGIN IMMEDIATE")
                finish(db, job, body, failed)
            break
        except sqlite3.OperationalError as error:
            if "locked" not in str(error).lower() and "busy" not in str(error).lower():
                raise
            time.sleep(1)
    catalog.notices.wake.set()
    return True
