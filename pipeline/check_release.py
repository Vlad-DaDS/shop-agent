"""Проверяю выпуск по сохраненным попыткам без повторных запросов к Ollama"""
from hashlib import sha256

from app.agent import MODEL
from app.store import ROOT
from .gate import passes
from .offline import check_inputs, evaluate_saved, read_json, select_release


def check_code(meta):
    # В первом эксперименте API и модулей Airflow еще не было
    files = sorted((ROOT / "app").glob("*.py")) + sorted((ROOT / "pipeline").glob("*.py"))
    if meta["git_commit"].startswith("9332200"):
        original = {"__init__.py", "agent.py", "store.py", "evaluate.py",
                    "gate.py", "run.py", "tracking.py"}
        files = [file for file in files if file.name in original]
    files.append(ROOT / "requirements.txt")
    source = "\n".join(file.read_text(encoding="utf-8") for file in files)
    if sha256(source.encode()).hexdigest() != meta["code_sha256"] or MODEL != meta["model"]:
        raise ValueError("Код эксперимента или модель изменились. Нужна новая оценка")


def load_version(version=None):
    comparison = check_inputs()
    check_code(comparison["metadata"])
    scores = evaluate_saved(comparison, demo=False)
    winner = select_release(scores, comparison)
    if not winner:
        raise ValueError("Выпуск заблокирован проверкой качества")

    # У заблокированного запуска нет release.json, предыдущий выпуск сохраняется
    files = sorted((ROOT / "artifacts/airflow").glob("*/release.json"))
    if not files:
        raise ValueError("Нет выпуска Airflow")
    release = read_json(files[-1])
    states = read_json(files[-1].with_name("states.json"))
    tasks = ("prepare", "evaluate", "validate", "publish")
    if (states["state"] != "success" or states["demo_block"]
            or any(states["tasks"][task] != "success" for task in tasks)
            or release != {**winner, "airflow_run_id": states["run_id"]}):
        raise ValueError("Результат Airflow не совпадает с проверенным выпуском")

    # Откат разрешаю только на исходную версию, если она прошла тот же порог
    active = version or winner["version"]
    if active not in ("baseline", winner["version"]) or not passes(scores[active]):
        raise ValueError("Эта версия не прошла проверку качества")

    return {
        "version": active,
        "model": MODEL,
        "run_id": comparison["run_ids"][active],
        "prompt_uri": winner["prompt_uri"] if active == winner["version"] else None,
        "prompt_sha256": comparison["metadata"]["prompt_sha256"],
        "eval_commit": winner["git_commit"],
        "airflow_run_id": states["run_id"] if active == winner["version"] else None,
    }


if __name__ == "__main__":
    try:
        info = load_version()
    except (OSError, ValueError, KeyError) as error:
        raise SystemExit(f"Выпуск заблокирован. {error}")
    print("Проверка пройдена", info["version"], info["run_id"])
