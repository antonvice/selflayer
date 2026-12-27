"""Reconstruct one first-turn Hermes request locally and print only token counts."""

import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3

from transformers import AutoTokenizer


def report(database, session, model_dir):
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        row = db.execute("""
            SELECT s.model,s.input_tokens,s.output_tokens,s.api_call_count,s.tool_call_count,
                   coalesce(sp.prompt,s.system_prompt) AS system,
                   coalesce(tp.prompt,s.tool_names) AS tools
              FROM sessions s LEFT JOIN system_prompts sp ON sp.hash=s.system_prompt_hash
              LEFT JOIN system_prompts tp ON tp.hash=s.tool_names WHERE s.id=?
        """, (session,)).fetchone()
        users = db.execute("SELECT content,api_content FROM messages WHERE session_id=? AND role='user' ORDER BY id",
                           (session,)).fetchall()
    if not row or len(users) != 1 or row["api_call_count"] != 1:
        raise ValueError("Select a session with one user turn and one recorded model call.")
    token = AutoTokenizer.from_pretrained(model_dir, local_files_only=True, trust_remote_code=False)
    def count(text):
        return len(token.encode(text, add_special_tokens=False))
    raw_user = users[0]["content"]
    messages = [{"role": "system", "content": row["system"]},
                {"role": "user", "content": users[0]["api_content"] or raw_user}]
    tools = json.loads(row["tools"])["tools"]
    def rendered(schemas):
        text = token.apply_chat_template(messages, tools=schemas, tokenize=False,
                                         add_generation_prompt=True, enable_thinking=False)
        return count(text)
    plain, full = rendered(None), rendered(tools)
    sections = {}
    start, name = 0, "persona and opening instructions"
    for boundary, following in [("\n# Finishing the job", "execution guidance"), ("\n## Skills", "skills"),
                                ("\n# Hermes runtime environment", "runtime")]:
        index = row["system"].find(boundary, start)
        if index >= 0:
            sections[name] = count(row["system"][start:index])
            name, start = following, index
    sections[name] = count(row["system"][start:])
    soul_file = database.parent / "SOUL.md"
    soul = soul_file.read_text().strip() if soul_file.is_file() else ""
    return {"model": row["model"], "provider_input": row["input_tokens"], "provider_output": row["output_tokens"],
            "user_characters": len(raw_user), "user_tokens": count(raw_user), "system_tokens": count(row["system"]),
            "system_sections": sections, "verified_persona_prefix_tokens": count(soul) if soul and row["system"].startswith(soul) else None,
            "tool_count": len(tools), "tools_called": row["tool_call_count"],
            "tool_schema_and_template_delta": full - plain, "reconstructed_total": full,
            "provider_minus_reconstruction": row["input_tokens"] - full,
            "tool_names": [t["function"]["name"] for t in tools]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=Path.home() / ".hermes/state.db")
    parser.add_argument("--session", required=True)
    parser.add_argument("--model-dir", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(report(args.db, args.session, args.model_dir), indent=2))
