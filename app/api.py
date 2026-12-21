"""Локальный HTTP-сервис магазина онлайн-курсов"""
import json
import os
from contextlib import asynccontextmanager, closing
from datetime import datetime, timezone
from time import perf_counter
from urllib.error import URLError
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from pipeline.check_release import load_version
from . import confirmations
from .agent import run_agent
from .store import ROOT, open_db

DB = ROOT / os.getenv("SHOP_DB", ".runs/api/shop.db")
LOG = ROOT / os.getenv("API_LOG", ".runs/api/requests.jsonl")
ACTIVE = load_version(os.getenv("AGENT_VERSION"))


@asynccontextmanager
async def lifespan(app):
    DB.parent.mkdir(parents=True, exist_ok=True)
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with closing(open_db(DB)) as db:
        confirmations.create_table(db)
    yield


app = FastAPI(title="Поддержка магазина онлайн-курсов", version="1.0", lifespan=lifespan)


class Customer(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    email: str = Field(max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$",
                       examples=["anna.belova@example.com"])


class Question(Customer):
    question: str = Field(min_length=1, max_length=500,
                          examples=["Какой статус и сумма у заказа A-107?"])


class Confirmation(Customer):
    confirmation_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    order_id: str = Field(pattern=r"^A-[0-9]{1,10}$")


class Answer(BaseModel):
    answer: str
    version: str
    request_id: str
    confirmation_id: str | None = None


@app.middleware("http")
async def log_request(request: Request, call_next):
    start = perf_counter()
    request.state.request_id = uuid4().hex
    try:
        response = await call_next(request)
    except Exception as exc:
        request.state.usage = {"error_type": type(exc).__name__}
        response = error(request, 500, "Внутренняя ошибка сервиса")
    response.headers["X-Request-ID"] = request.state.request_id
    # Пишу только шаблон маршрута, без адреса клиента, вопроса и ответа
    route = request.scope.get("route")
    event = {
        "time": datetime.now(timezone.utc).isoformat(),
        "request_id": request.state.request_id,
        "route": getattr(route, "path", "unknown"),
        "status": response.status_code,
        "version": ACTIVE["version"],
        "processing_ms": round((perf_counter() - start) * 1000, 2),
        **getattr(request.state, "usage", {}),
    }
    line = json.dumps(event)
    print(line, flush=True)
    try:
        with LOG.open("a", encoding="utf-8") as out:
            print(line, file=out)
    except OSError:
        print("Не удалось записать лог в файл", flush=True)
    return response


def error(request, status, detail):
    return JSONResponse(status_code=status, content={
        "detail": detail, "version": ACTIVE["version"], "request_id": request.state.request_id,
    })


@app.exception_handler(RequestValidationError)
async def invalid(request, exc):
    request.state.usage = {"model_calls": 0, "input_tokens": 0, "output_tokens": 0}
    return error(request, 422, "Укажите email и вопрос от 1 до 500 символов "
                 "или email, confirmation_id и order_id для подтверждения")


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/version")
def version():
    return ACTIVE


@app.post("/ask", response_model=Answer)
def ask(payload: Question | Confirmation, request: Request):
    """Вопрос о заказе или отдельное подтверждение возврата в течение пяти минут"""
    confirmation_id = None
    with closing(open_db(DB)) as db:
        if isinstance(payload, Confirmation):
            answer = confirmations.confirm(db, payload.email, payload.order_id, payload.confirmation_id)
            if answer is None:
                return error(request, 409, "Подтверждение недействительно или истекло")
            request.state.usage = {"model_calls": 0, "input_tokens": 0, "output_tokens": 0}
        else:
            # В первом запросе всегда останавливаюсь до изменения заказа
            prompts = []

            def defer(prompt):
                prompts.append(prompt)
                return ""

            try:
                result = run_agent(db, payload.email, payload.question, defer, ACTIVE["version"])
            except (TimeoutError, URLError) as exc:
                if isinstance(getattr(exc, "reason", exc), TimeoutError):
                    return error(request, 504, "Истекло время ожидания Ollama")
                return error(request, 502, "Нет ответа от Ollama. Проверьте адрес и модель")
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                return error(request, 502, "Не удалось обработать ответ Ollama")

            steps = result["steps"]
            request.state.usage = {
                "model_calls": len(steps),
                "truncated": any(s["done_reason"] == "length" for s in steps),
                "input_tokens": sum(s["input"] for s in steps),
                "output_tokens": sum(s["output"] for s in steps),
            }
            answer = result["answer"]
            if prompts:
                order_id = result["trace"][-1]["order_id"]
                answer, confirmation_id = confirmations.offer(db, payload.email, order_id)

    return Answer(answer=answer, version=ACTIVE["version"],
                  request_id=request.state.request_id, confirmation_id=confirmation_id)
