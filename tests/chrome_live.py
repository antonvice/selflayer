"""Opt-in macOS smoke test. Run with the path to whisperpunk-actions, leaving Chrome focused."""
import json
import subprocess
import sys
import time
from urllib.parse import quote


def chrome(script):
    return subprocess.check_output([
        "osascript", "-e", f'tell application id "com.google.Chrome"\n{script}\nend tell'
    ], text=True).strip()


def fixture(script):
    return chrome(f'''repeat with w in windows
        if (id of w as text) is "{window}" then
            {script}
            exit repeat
        end if
    end repeat''')


def request(kind, label="", *, expected=None, indexed=None):
    assert chrome('return id of front window as text') == window
    assert fixture('return URL of active tab of w').startswith(url)
    page = {"kind": kind, "label": label}
    with subprocess.Popen([sys.argv[1], "--live"], stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, text=True) as child:
        def send(body):
            print(json.dumps(body), file=child.stdin, flush=True)
            return json.loads(child.stdout.readline())
        assert send("begin").get("ready")
        step = {"find": label} if kind == "find" else {"page": page}
        result = send({"plan": {"steps": [step], "read": False, "expected": expected, "indexed": indexed}})
        print(kind, label, result.get("message", result.get("error")), flush=True)
        return result


if __name__ == "__main__":
    html = """<meta charset="utf-8"><title>Selflayer test 412</title>
    <button onclick="document.title='Details confirmed'">Show details</button>
    <a href="#hello" onclick="document.title='News opened'">News</a>
    <label>Search<input type="search" onfocus="document.title='Focused'"></label>
    <button disabled>Absent</button><input type=password aria-label="Secret">
    <button>Double</button><button>Double</button>
    <button onclick="document.title='Russian done'">Справка</button>
    <div style="height:2400px"></div><button>Far below</button>
    <h2>References</h2><div style="height:1200px"></div>"""
    url = 'data:text/html,' + quote(html)
    window = chrome(f'''set w to make new window
        set URL of first tab of w to "{url}"
        activate
        return id of w as text''')
    try:
        time.sleep(1)
        listing = request("list")["message"]
        assert "Show details" in listing and "Search" in listing and "Secret" not in listing
        for kind, label in [("click","double"), ("button","absent"), ("field","secret"),
                            ("button","far below"), ("link","show details")]:
            assert "error" in request(kind, label)
        for kind, label, title in [("field","search","Focused"), ("button","справка","Russian done"),
                                   ("click","show details","Details confirmed"), ("link","news","News opened")]:
            assert "message" in request(kind, label)
            time.sleep(.4)
            assert fixture("return title of active tab of w") == title, title
        target = request("find", "Body-only topic 412", indexed=[url])["target"]
        assert target["url"].startswith(url)
        assert request("sources", expected=target)["message"] == "Found References"
        assert request("article", expected=target)["target"] == target
        assert "error" in request("article", expected=dict(target, tab_id="wrong"))
    finally:
        fixture(f'if (count tabs of w) is 1 and (URL of tab 1 of w starts with "{url}") then close w')
