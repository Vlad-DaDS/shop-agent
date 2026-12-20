"""Сравнение двух версий агента с общей системной инструкцией."""
import os

import mlflow
import mlflow.genai

from app.agent import SYSTEM
from app.store import ROOT
from .evaluate import REPEATS, DATASET
from .gate import MIN_RATE, passes


def connect():
    uri = os.getenv("MLFLOW_TRACKING_URI", f"sqlite:///{ROOT.as_posix()}/mlflow.db")
    mlflow.set_tracking_uri(uri)
    mlflow.set_experiment("shop-agent")


def log_version(folder, version, meta, metrics):
    with mlflow.start_run(run_name=version) as run:
        mlflow.set_tags({"git_commit": meta["git_commit"], "eval_version": meta["eval_sha256"],
                         "comparison": folder.name, "quality_gate": str(passes(metrics))})
        mlflow.log_params({"model": meta["model"], "model_digest": meta["model_digest"],
                           "agent_version": version, "normalize_ids": version == "candidate",
                           "prompt_sha256": meta["prompt_sha256"],
                           "temperature": meta["temperature"], "think": meta["think"],
                           "num_predict": meta["num_predict"], "chat_timeout": meta["chat_timeout"],
                           "repeats": REPEATS, "threshold": MIN_RATE, "max_steps": 4,
                           "python": meta["python"], "mlflow": mlflow.__version__})
        mlflow.log_metrics(metrics)
        mlflow.log_text(SYSTEM, "prompt.txt")
        for path in [DATASET, DATASET.with_name("rubric.md"),
                     folder / "metadata.json", folder / f"{version}.jsonl"]:
            mlflow.log_artifact(str(path))
        return run.info.run_id


def register(version, run_id):
    prompt = mlflow.genai.register_prompt(
        name="shop-agent", template=SYSTEM,
        commit_message=f"{version}, MLflow run {run_id}",
        tags={"run_id": run_id, "variant": version},
    )
    mlflow.MlflowClient().set_tag(run_id, "prompt_uri", prompt.uri)
    return prompt.uri
