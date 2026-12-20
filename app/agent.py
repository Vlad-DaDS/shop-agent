
import json
import os
import re
from contextlib import closing
from time import perf_counter
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from .store import can_refund, find_orders, get_order, open_db, refund

MODEL = os.getenv("LLM_MODEL", "qwen3:4b-instruct")
URL = os.getenv("OLLAMA_URL", "http://127.0.0.1:11434")
CHAT_TIMEOUT = 120
NUM_PREDICT = 256  # Максимум новых токенов за один ответ модели
SYSTEM = """Ты помогаешь с заказами магазина онлайн-курсов. Отвечай кратко на русском.
Покупатель уже указал email. Программа сама передаст его в инструменты.
Для списка заказов вызови find_orders. Для статуса, суммы или возможности
возврата вызови get_order. Для оформления возврата по прямой просьбе вызови refund.
Бери номера только из вопроса. Используй факты из результата инструмента.
paid — оплачен, refunded — возврат оформлен, cancelled — отменён.
Если вопрос не о заказах, ответь: Напишите на support@example.com"""

VERSIONS = ("baseline", "candidate")


# Описываем модели доступные функции и их аргументы
def tool(name, description, *params):
    return {"type": "function",
            "function": {"name": name,
                         "description": description,
                         "parameters": {"type": "object",
                                        "properties": {p: {"type": "string"} for p in params},
                                        "required": list(params)},
                                        }}


TOOLS = [
    tool("find_orders", "Показать список заказов текущего покупателя"),
    tool("get_order", "Узнать статус, сумму и доступность возврата по номеру", "order_id"),
    tool("refund", "Запросить подтверждение и оформить возврат по номеру", "order_id"),
]


def chat(messages):
    # Локальный API Ollama. Один JSON-ответ за вызов, без потока фрагментов
    body = {"model": MODEL, "messages": messages, "tools": TOOLS,
            "stream": False, "think": False,
            "options": {"temperature": 0, "num_predict": NUM_PREDICT}}
    request = Request(URL.rstrip("/") + "/api/chat", data=json.dumps(body).encode(),
                      headers={"Content-Type": "application/json"})
    with urlopen(request, timeout=CHAT_TIMEOUT) as response:
        return json.load(response)


def normalize_ids(question):
    # Латинская A и русская А выглядят одинаково. В SQLite используется латинская
    return re.sub(r"\b[AaАа]\s*[-‑–]\s*(\d+)\b", r"A-\1", question)


def run_agent(db, email, question, confirm=input, version="baseline"):
    email, question = email.strip(), question.strip()
    if not email or not question:
        raise ValueError("Введите email и вопрос о заказе.")

    if version not in VERSIONS:
        raise ValueError("Версия агента должна быть baseline или candidate.")
    if version == "candidate":
        question = normalize_ids(question)
    messages = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": question}]
    order_ids = re.findall(r"\bA-\d+\b", question.upper())
    trace, steps = [], []
    start = perf_counter()

    def result(answer):
        return {"answer": answer, "version": version, "trace": trace, "steps": steps,
                "tokens": sum(s["input"] + s["output"] for s in steps),
                "seconds": round(perf_counter() - start, 2)}

    # Каждый шаг это один запрос к модели, а лимит не даёт ей зациклиться
    for step in range(1, 5):
        response = chat(messages)
        steps.append({"step": step, "input": response.get("prompt_eval_count", 0),
                      "output": response.get("eval_count", 0),
                      "done_reason": response.get("done_reason")})
        # В оборванном ответе могут быть неполные аргументы для возврата.
        if response.get("done_reason") == "length":
            return result(f"Ответ прерван по лимиту в {NUM_PREDICT} токенов. Действие не выполнено.")
        message = response["message"]
        messages.append(message)
        calls = message.get("tool_calls")
        if not calls:
            # Без проверки базы у нас нет оснований сообщать статус или сумму заказа; направим в тех.поддержку
            if not trace:
                return result("Напишите на support@example.com")
            return result(message["content"])

        for call in calls:
            function = call["function"]
            name = function["name"]
            args = function.get("arguments") or {}
            order_id = args.get("order_id") if isinstance(args, dict) else None
            trace.append({"step": step, "tool": name,
                          "order_id": order_id if order_id in order_ids else None})

            # Email всегда берём из ввода покупателя
            if name == "find_orders":
                data = find_orders(db, email)
                if not data:
                    return result("По этому email заказы не найдены.")
            elif order_id not in order_ids:
                return result("Укажите номер заказа в вопросе, например A-107.")
            elif name == "get_order":
                data = get_order(db, email, order_id)
                if not data:
                    return result("Заказ не найден для указанного email.")
                data["can_refund"] = can_refund(data)
            elif name == "refund":
                # оформление возврата с подтверждением от покупателя
                return result(refund(db, email, order_id, confirm))
            else:
                return result("Неизвестный инструмент. Операция не выполнена.")

            # В Ollama результат связывается с функцией по полю tool_name
            messages.append({"role": "tool", "tool_name": name,
                             "content": json.dumps(data, ensure_ascii=False)})
    return result("Не удалось получить ответ за 4 запроса.")


if __name__ == "__main__":
    email = input("Email покупателя: ")
    question = input("Вопрос: ")
    try:
        with closing(open_db()) as db:
            response = run_agent(db, email, question, version=os.getenv("AGENT_VERSION", "baseline"))
        print("Ответ:", response["answer"])
        print("Вызовы:", response["trace"])
        print("Токены:", response["tokens"], "Время (с):", response["seconds"])
    except HTTPError as error:
        raise SystemExit(f"Ошибка HTTP {error.code}. Проверьте ollama list и модель {MODEL}.")
    except OSError:
        raise SystemExit("Ollama не ответила. Проверьте запуск приложения и адрес " + URL)
    except ValueError as error:
        raise SystemExit(str(error))
