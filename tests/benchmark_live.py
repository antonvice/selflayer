"""Synthetic choice benchmark. Uses installed GLiDE only, without capture or execution."""
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from glide_mlx import Glide, live

CASES = [
    ("left", "Move this window to the left", "Перемести окно влево"),
    ("right", "Move this window to the right", "Перемести окно вправо"),
    ("center", "Center this window", "Окно по центру"),
    ("maximize", "Maximize this window", "Разверни окно"),
    ("down", "Scroll down", "Прокрути вниз"),
    ("up", "Scroll up", "Прокрути вверх"),
    ("search", "Focus search", "Открой поиск"),
]


if __name__ == "__main__":
    start = time.monotonic()
    model = Glide()
    print(f"Cold GLiDE load {time.monotonic() - start:.2f}s")
    times = []
    for language, column in [("en", 1), ("ru", 2)]:
        correct = accepted = 0
        for index, row in enumerate(CASES):
            options = ["center", "left", "right", "maximize"]
            if index >= 4:
                options.extend(["up", "down", "search"])
            start = time.monotonic()
            result = live(model, dict(actions=options, changes=len(times) % 2, text=row[column]))
            times.append(time.monotonic() - start)
            correct += result["choice"] == row[0]
            accepted += result["choice"] == row[0] and result["confidence"] >= 0.4
        print(f"{language}: {correct}/{len(CASES)} correct, {accepted} pass the confidence gate")
    print(f"Median classifier only {statistics.median(times) * 1000:.0f} ms")
