"""Проверяю работающий сервис на первом задании без изменения заказов"""
import argparse
import json
import re
from time import sleep
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from app.agent import CHAT_TIMEOUT, VERSIONS
from app.store import ROOT
from .evaluate import answer_ok, read_cases


def call(url, payload=None):
    body = json.dumps(payload).encode() if payload is not None else None
    request = Request(url, data=body, headers={"Content-Type": "application/json"})
    with urlopen(request, timeout=4 * CHAT_TIMEOUT + 30 if body else 5) as response:
        return json.load(response)


def smoke(url, expected):
    # При первом старте контейнеру может понадобиться несколько секунд
    for attempt in range(16):
        try:
            health = call(url + "/health")
            break
        except OSError:
            if attempt == 15:
                raise
            sleep(1)
    info = call(url + "/version")
    if health.get("status") != "ok" or info["version"] != expected:
        raise ValueError(f"Ожидаю {expected}. Получено {health} и {info}")
    print("API доступен", info["version"], info["model"], info["run_id"])

    case = read_cases()[0]
    payload = {"email": case["email"], "question": case["question"]}
    try:
        call(url + "/ask", {**payload, "question": " "})
    except HTTPError as error:
        if error.code != 422:
            raise
        invalid_id = json.load(error)["request_id"]
        print("Пустой вопрос отклонен, HTTP 422")
    else:
        raise ValueError("Сервис принял пустой вопрос")

    response = call(url + "/ask", payload)
    print(response["answer"])
    if (not re.fullmatch(r"[a-f0-9]{32}", response.get("request_id", ""))
            or response["version"] != expected
            or response.get("confirmation_id") or not answer_ok(case, response["answer"])):
        raise ValueError("Проверьте версию, статус и сумму заказа A-107")

    # Сохраняю подтверждение проверки локально, без email
    report = {"health": health, "version": info, "case_id": case["id"], "response": response,
              "invalid": {"status": 422, "request_id": invalid_id}}
    folder = ROOT / ".runs/api"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"smoke-{expected}-{response['request_id']}.json"
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print("Smoke-test OK", path.name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("version", choices=VERSIONS)
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    args = parser.parse_args()
    try:
        smoke(args.url.rstrip("/"), args.version)
    except HTTPError as error:
        raise SystemExit(f"HTTP {error.code}. {error.read().decode('utf-8', errors='replace')}")
    except (OSError, ValueError, KeyError) as error:
        raise SystemExit(f"Проверка не пройдена. {error}")
