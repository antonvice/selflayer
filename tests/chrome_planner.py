"""Opt-in Mac smoke test. Pass a built actions helper. Uses only a disposable Chrome window."""
import json
from pathlib import Path
import subprocess
import sys
import time
from urllib.parse import quote

import chrome_live as browser

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import live_planner
import studio_api


def execute(steps=None, text=None, reference=None, deny=False, resolve=None):
    assert browser.chrome('return id of front window as text') == browser.window
    assert browser.fixture('return URL of active tab of w').startswith(prefix)
    with subprocess.Popen([sys.argv[1], "--live", "--tools"], stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, text=True) as child:
        def send(body):
            print(json.dumps(body), file=child.stdin, flush=True)
            return json.loads(child.stdout.readline())
        state = send("begin")
        assert state.get("ready") and state["app"] == live_planner.CHROME
        if text:
            cmd = dict(text=text, state=state, choices=reference and reference["choices"])
            proposed = live_planner.plan(cmd, studio_api.propose_live)
            steps = proposed["plan"]["steps"]
            print(steps, flush=True)
            assert all("page" in s or s.get("focus") == live_planner.CHROME for s in steps)
        result = send({"plan":dict(steps=steps, read=False, reference=reference, interactive=True)})
        effects = []
        while "checkpoint" in result:
            event=result["checkpoint"]
            if "options" in event:
                assert resolve in event["options"]
                result=send({"choice":event["options"].index(resolve)+1})
                continue
            effect=event["effect"]
            effects.append(effect)
            result=send("continue" if effect=="read" else "cancel" if deny else "approved")
        result["effects"]=effects
        print(result.get("message", result.get("error")), flush=True)
        return result


def page(kind, label=""):
    return {"page":dict(kind=kind, label=label)}


if __name__ == "__main__":
    prefix = 'data:text/html,LiveTest5150'
    url = prefix + quote("""<meta charset="utf-8"><title>Live test</title>
    <button aria-label="Filters" onclick="
        setTimeout(()=>document.querySelector('section').hidden=false,380)">+</button>
    <section hidden><button role="menuitem" onclick="document.title='Recent applied'">Recent</button></section>
    <button aria-label="Toggle chart" role="checkbox" aria-checked="false"
        onclick="this.setAttribute('aria-checked','true');document.title='Chart visible'">Chart</button>
    <button>Inert</button><button aria-hidden="true">Hidden</button>""")
    browser.window = browser.chrome(f'''set w to make new window
        set URL of first tab of w to "{url}"
        activate
        return id of w as text''')
    try:
        time.sleep(.8)
        before = execute([page("list")])["controls"]
        assert [row["label"] for row in before["choices"]] == ["Filters", "Toggle chart", "Inert"]
        blocked = execute([page("click","Toggle chart")],deny=True)
        assert "error" in blocked and blocked["effects"][-1]=="write",blocked
        assert browser.fixture("return title of active tab of w")=="Live test"
        alternative=execute([page("click","Options")],deny=True,resolve="Filters")
        assert "error" in alternative and alternative["effects"][-1]=="visual",alternative
        result = execute(text="Expand Filters then pick Recent")
        assert "Recent appeared" in result.get("message",""), result.get("error")
        assert browser.fixture("return title of active tab of w") == "Recent applied"
        assert "error" in execute(text="click the second one", reference=before)
        fresh = execute([page("list")])["controls"]
        assert "Recent" in [row["label"] for row in fresh["choices"]]
        result = execute(text="click the second one", reference=fresh)
        assert "message" in result and browser.fixture("return title of active tab of w") == "Chart visible"
        inert = execute([page("click","Inert")])
        assert "unverified" in inert["message"] and not inert["verified"]
        assert "unverified" in execute([page("click","Inert"),page("click","Recent")])["error"]
        assert browser.fixture("return title of active tab of w") == "Chart visible"
    finally:
        browser.fixture(f'if (count tabs of w) is 1 and (URL of tab 1 of w starts with "{url}") then close w')
