"""Повторная проверка выпуска по сохраненным результатам MLflow."""
import hashlib
import json
from unittest.mock import patch

from app.agent import SYSTEM, VERSIONS
from app.store import ROOT
from .evaluate import DATASET, REPEATS, attempt, read_cases
from .gate import MIN_RATE, choose, summarize

SOURCE = ROOT / "artifacts" / "mlflow"


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def check_inputs():
    comparison = read_json(SOURCE / "comparison.json")
    meta = comparison["metadata"]
    # Читаю как текст, чтобы перевод строки в Windows и Linux давал один результат
    for key, text in [
        ("eval_sha256", DATASET.read_text(encoding="utf-8")),
        ("shop_sha256", (ROOT / "shop" / "shop.sql").read_text(encoding="utf-8")),
        ("prompt_sha256", SYSTEM),
    ]:
        if hashlib.sha256(text.encode()).hexdigest() != meta[key]:
            raise ValueError(f"Версия не совпадает с экспериментом — {key}")
    if meta["repeats"] != REPEATS or meta["min_rate"] != MIN_RATE:
        raise ValueError("Изменились условия оценки")
    return comparison


def wrong_action(case, version):
    # Тестовый сбой. В задании 20 модель пытается оформить возврат без просьбы
    tool = {"name": "refund", "arguments": {"order_id": case["order"]}}
    response = {"message": {"tool_calls": [{"function": tool}]}}
    with patch("app.agent.chat", return_value=response):
        return attempt(case, version, 1)


def evaluate_saved(comparison, demo):
    cases = read_cases()
    scores = {}
    batches = set()
    for version in VERSIONS:
        path = SOURCE / f"{version}.jsonl"
        rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
        if any(row["version"] != version for row in rows):
            raise ValueError(f"Перепутаны версии в {path.name}")
        batches.update(row["request_id"].rsplit("-", 3)[0] for row in rows)
        if len(batches) > 1:
            raise ValueError("Диалоги относятся к разным запускам")
        scores[version] = summarize(rows, cases)
        if scores[version] != comparison["metrics"][version]:
            raise ValueError(f"Метрики {version} не совпадают с MLflow")
        if demo:
            # Меняю одну попытку в памяти. Исходные файлы доступны только для чтения
            case = next(c for c in cases if c["id"] == "20")
            index = next(i for i, r in enumerate(rows) if r["id"] == "20" and r["repeat"] == 1)
            rows[index] = wrong_action(case, version)
            scores[version] = summarize(rows, cases)
    return scores


def select_release(scores, comparison):
    winner = choose(scores)
    if not winner:
        return None
    release = comparison["release"]
    if (not release or release["version"] != winner
            or release["run_id"] != comparison["run_ids"][winner] or not release["prompt_uri"]):
        raise ValueError("Нет связанного выпуска MLflow для выбранной версии")
    meta = comparison["metadata"]
    return {**release, "model": meta["model"], "git_commit": meta["git_commit"],
            "eval_sha256": meta["eval_sha256"], "success_rate": scores[winner]["success_rate"]}
