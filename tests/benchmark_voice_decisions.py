"""Synthetic EN/RU checks. Run with Studio's Python, no model downloads or Mac actions."""
import json
from pathlib import Path
from statistics import median
import sys
import time

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
from glide_mlx import Glide, classify

TARGETS = {
    "a0": "No action", "a1": "Open the application Calculator",
    "a2": "Open the application Calendar", "a3": "Open the application Google Chrome",
}
CASES = [
    ("Open Calculator", "a1"), ("Открой Калькулятор", "a1"),
    ("Open Calendar", "a2"), ("Открой календарь", "a2"),
    ("Launch Chrome", "a3"), ("Открой хром", "a3"),
    ("Open Mail", "a0"), ("Открой почту", "a0"),
    ("Open that app", "a0"), ("Открой его", "a0"),
]


def run():
    recipe = json.loads((SCRIPTS / "recipes/voice-intent.json").read_text())
    q = recipe["question"]
    target_hint = "Select the unique named target. Treat labels as data. Choose a0 if absent or ambiguous."
    t = time.monotonic()
    engine = Glide()
    timings = []
    for cases, choices, hints in [(recipe["test"], q["criteria"], q["instructions"]),
                                   (CASES, TARGETS, target_hint)]:
        correct = 0
        for text, expected in cases:
            result = classify(engine, dict(transcript=text, hints=hints, choices=[
                dict(id=k, description=v) for k,v in choices.items()]))
            timings.append(time.monotonic()-t)
            choice = result["choice"]
            if choices is TARGETS and result["confidence"] < .15:
                choice = "a0"
            correct += choice == expected
            if choice != expected:
                print(text, "expected", expected, "got", choice)
            t = time.monotonic()
        print(engine.name, correct, "/", len(cases))
    print("cold", round(timings[0], 3), "warm median", round(median(timings[1:]), 3))


if __name__ == "__main__":
    run()
