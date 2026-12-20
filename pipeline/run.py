"""python -m pipeline.run --smoke  /  python -m pipeline.run"""
import argparse
import hashlib
import json
import platform
import subprocess
from datetime import datetime, timezone
from urllib.request import urlopen

from app.agent import CHAT_TIMEOUT, MODEL, NUM_PREDICT, SYSTEM, URL, VERSIONS
from app.store import ROOT
from . import tracking
from .evaluate import DATASET, REPEATS, attempt, read_cases
from .gate import MIN_RATE, choose, summarize

RUNS = ROOT / ".runs"


def save(path, value):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def checksum(*files):
    # Одинаковый хеш при LF в Linux и CRLF в Windows.
    data = "\n".join(file.read_text(encoding="utf-8") for file in files)
    return hashlib.sha256(data.encode()).hexdigest()


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True, encoding="utf-8").strip()


def ollama(route):
    with urlopen(URL.rstrip("/") + route, timeout=10) as response:
        return json.load(response)


def prepare():
    cases = read_cases()
    models = ollama("/api/tags")["models"]
    model = next((m for m in models if m["name"] == MODEL), None)
    if not model:
        raise ValueError(f"Модель {MODEL} не найдена. Проверьте ollama list.")
    code = sorted((ROOT / "app").glob("*.py")) + sorted((ROOT / "pipeline").glob("*.py"))
    meta = {"git_commit": git("rev-parse", "HEAD"),
            "dirty": bool(git("status", "--porcelain", "--", "app", "pipeline", "eval", "shop", "requirements.txt")),
            "python": platform.python_version(), "mlflow": tracking.mlflow.__version__,
            "model": MODEL, "model_digest": model["digest"], "ollama": ollama("/api/version")["version"],
            "source": "https://ollama.com/library/" + MODEL, "temperature": 0, "think": False,
            "num_predict": NUM_PREDICT, "chat_timeout": CHAT_TIMEOUT,
            "prompt_sha256": hashlib.sha256(SYSTEM.encode()).hexdigest(),
            "code_sha256": checksum(*code, ROOT / "requirements.txt"),
            "shop_sha256": checksum(ROOT / "shop/shop.sql"), "eval_sha256": checksum(DATASET),
            "repeats": REPEATS, "min_rate": MIN_RATE, "command": "python -m pipeline.run"}
    return cases, meta


def work_folder(meta):
    RUNS.mkdir(exist_ok=True)
    # После остановки продолжаю лишь при совпадении всех входов.
    for folder in sorted(RUNS.glob("run-*"), reverse=True):
        info = folder / "metadata.json"
        if info.exists() and not (folder / "comparison.json").exists() and load(info) == meta:
            return folder
    folder = RUNS / datetime.now(timezone.utc).strftime("run-%Y%m%d-%H%M%S-%f")
    folder.mkdir()
    save(folder / "metadata.json", meta)
    return folder


def evaluate(folder, cases, version):
    cache = folder / version
    cache.mkdir(exist_ok=True)
    rows = []
    for repeat in range(1, REPEATS + 1):
        for case in cases:
            path = cache / f"{case['id']}-{repeat}.json"
            if not path.exists():
                row = attempt(case, version, repeat)
                row["request_id"] = f"{folder.name}-{version}-{path.stem}"
                save(path, row)
                status = "OK" if row["ok"] else ", ".join(row["errors"])
                print(f"{version} {len(rows)+1}/{len(cases)*REPEATS} | {path.stem} | {status}", flush=True)
            rows.append(load(path))
    with (folder / f"{version}.jsonl").open("w", encoding="utf-8") as out:
        for row in rows:
            print(json.dumps(row, ensure_ascii=False), file=out)
    return rows


def validate(rows, cases):
    scores = {v: summarize(records, cases) for v, records in rows.items()}
    return scores, choose(scores)


def publish(folder, winner, run_id):
    uri = tracking.register(winner, run_id)
    release = {"version": winner, "run_id": run_id, "prompt_uri": uri}
    save(folder / "release.json", release)
    return release


def run(smoke=False):
    cases, meta = prepare()
    tracking.connect()
    if smoke:
        # Обе версии получают одинаковые вопросы о статусе и возврате.
        passed = True
        for case in (cases[0], cases[7]):
            for version in VERSIONS:
                print(f"{version} | задание {case['id']} | {case['question']}", flush=True)
                row = attempt(case, version, 1)
                print(row["answer"], row["trace"], "Ошибки", row["errors"])
                print("Время (с)", row["seconds"], "Шаги", row["steps"], flush=True)
                if not row["ok"]:
                    passed = False
        print("Пробные ответы не включены в итоговую оценку.")
        return passed

    folder = work_folder(meta)
    print("Результаты", folder, flush=True)
    rows = {v: evaluate(folder, cases, v) for v in VERSIONS}
    scores, winner = validate(rows, cases)
    ids = {}
    for name, metrics in scores.items():
        ids[name] = tracking.log_version(folder, name, meta, metrics)
        print(name, metrics, ids[name])
    errors = [r for items in rows.values() for r in items if not r["ok"]]
    save(folder / "errors.json", errors)
    release = publish(folder, winner, ids[winner]) if winner else None
    summary = {"metadata": meta, "metrics": scores, "run_ids": ids, "release": release}
    save(folder / "comparison.json", summary)
    print("Выпуск", release or "заблокирован")
    print(folder / "comparison.json")
    return bool(release)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--smoke", action="store_true", help="Проверить два задания на обеих версиях без публикации")
    try:
        passed = run(parser.parse_args().smoke)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        raise SystemExit(f"Запуск прерван. {error}")
    if not passed:
        raise SystemExit(1)
