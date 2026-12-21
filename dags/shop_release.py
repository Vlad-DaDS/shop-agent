"""Проверка сохраненных диалогов и публикация локального файла выпуска."""
import os
from pathlib import Path

from airflow.sdk import dag, get_current_context, task

from app.store import ROOT
from pipeline.offline import check_inputs, evaluate_saved, read_json, save, select_release


def output_dir(run_id):
    # Для каждого запуска своя папка, без двоеточий в имени для Windows
    return ROOT / "artifacts" / "airflow" / run_id.replace(":", "-")


@dag(schedule=None, catchup=False)
def shop_release():
    @task
    def prepare():
        folder = output_dir(get_current_context()["run_id"])
        comparison = check_inputs()
        save(folder / "input.json", comparison)
        return str(folder)

    @task
    def evaluate(folder):
        path = Path(folder)
        demo = os.getenv("DEMO_BLOCK") == "1"
        scores = evaluate_saved(read_json(path / "input.json"), demo)
        save(path / "evaluation.json", {"demo_block": demo, "metrics": scores})
        return folder

    @task
    def validate(folder):
        path = Path(folder)
        result = read_json(path / "evaluation.json")
        release = select_release(result["metrics"], read_json(path / "input.json"))
        if not release:
            raise ValueError("Выпуск заблокирован проверкой качества")
        if result["demo_block"]:
            raise ValueError("Проверка пропустила тестовый сбой")
        return {"folder": folder, "release": release}

    @task
    def publish(decision):
        release = {**decision["release"], "airflow_run_id": get_current_context()["run_id"]}
        save(Path(decision["folder"]) / "release.json", release)

    # Через XCom передаю путь и решение, сами диалоги остаются в файлах
    prepared = prepare()
    scores = evaluate(prepared)
    decision = validate(scores)
    publish(decision)


workflow = shop_release()


if __name__ == "__main__":
    run = workflow.test()
    report = {
        "dag_id": run.dag_id, "run_id": run.run_id, "state": run.state,
        "demo_block": os.getenv("DEMO_BLOCK") == "1",
        "upstream": {t.task_id: sorted(t.upstream_task_ids) for t in workflow.tasks},
        "tasks": {t.task_id: t.state for t in run.get_task_instances()},
    }
    save(output_dir(run.run_id) / "states.json", report)
    print("Airflow", run.run_id, run.state, report["tasks"])
    raise SystemExit(0 if run.state == "success" else 1)
