"""Сводка по журналу API за время наблюдения"""
import argparse
import json
from collections import Counter
from pathlib import Path
from statistics import mean, median

from app.store import ROOT

LOG = ROOT / "artifacts" / "api" / "requests-docker.jsonl"


def summarize(rows):
    questions = [r for r in rows if r["route"] == "/ask"]
    # Быстрые отказы на некорректный ввод считаю отдельно от времени ответа
    answers = [r for r in questions if r["status"] == 200]
    times = [r["processing_ms"] / 1000 for r in answers]

    return {
        "requests": len(rows),
        "http_status": Counter(r["status"] for r in rows),
        "server_errors": sum(500 <= r["status"] < 600 for r in rows),
        "ask_status": Counter(r["status"] for r in questions),
        "ask_200": {
            "count": len(answers),
            "mean_seconds": round(mean(times), 3) if times else None,
            "median_seconds": round(median(times), 3) if times else None,
            "max_seconds": round(max(times), 3) if times else None,
            "model_calls": sum(r["model_calls"] for r in answers),
            "input_tokens": sum(r["input_tokens"] for r in answers),
            "output_tokens": sum(r["output_tokens"] for r in answers),
        },
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("log", type=Path, nargs="?", default=LOG, help="Путь к файлу JSONL")
    path = parser.parse_args().log
    with path.open(encoding="utf-8-sig") as file:
        rows = [json.loads(line) for line in file if line.strip()]
    print(json.dumps(summarize(rows), indent=2))
