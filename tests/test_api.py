"""Проверки HTTP-запросов с временной SQLite и подменой вызова модели"""
import json
import unittest
from contextlib import closing, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.error import URLError

from fastapi.testclient import TestClient

from app import api
from app.store import get_order, open_db
from pipeline.check_release import load_version
from pipeline.evaluate import read_cases
from pipeline.offline import check_inputs

ANNA = "anna.belova@example.com"
BORIS = "boris.kovalev@example.com"


def tool(name, order):
    call = {"function": {"name": name, "arguments": {"order_id": order}}}
    return {"message": {"tool_calls": [call]}, "prompt_eval_count": 10, "eval_count": 4}


class ApiTest(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(api, "DB", folder / "test.db"))
        self.enterContext(patch.object(api, "LOG", folder / "requests.jsonl"))
        self.enterContext(redirect_stdout(StringIO()))
        self.model = self.enterContext(patch("app.agent.chat"))
        self.client = self.enterContext(TestClient(api.app))

    def ask(self, text):
        return self.client.post("/ask", json={"email": ANNA, "question": text})

    def test_health_and_version(self):
        self.assertEqual(self.client.get("/health").json()["status"], "ok")
        info = self.client.get("/version").json()
        self.assertEqual(info["run_id"], check_inputs()["run_ids"][info["version"]])
        self.model.assert_not_called()

    def test_answer_and_log(self):
        self.model.side_effect = [tool("get_order", "A-107"),
                                  {"message": {"content": "Оплачен, 7920 руб."},
                                   "prompt_eval_count": 12, "eval_count": 3}]
        response = self.ask(read_cases()[0]["question"])
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertIn("7920", data["answer"])
        self.assertEqual(data["version"], api.ACTIVE["version"])
        self.assertEqual(response.headers["X-Request-ID"], data["request_id"])
        text = api.LOG.read_text(encoding="utf-8")
        event = json.loads(text)
        self.assertEqual(event["request_id"], data["request_id"])
        self.assertEqual(event["status"], 200)
        self.assertEqual((event["input_tokens"], event["output_tokens"]), (22, 7))
        for private in (ANNA, "A-107", "7920", "question", "answer"):
            self.assertNotIn(private, text)

    def test_bad_input_skips_model(self):
        for body in [{}, {"email": ANNA, "question": "   "}, {"email": "x", "question": "?"},
                     {"email": ANNA, "question": "x" * 501},
                     {"email": ANNA, "question": "A-107", "order_id": "A-107", "confirmation_id": "a" * 32}]:
            response = self.client.post("/ask", json=body)
            self.assertEqual(response.status_code, 422)
            self.assertNotIn(ANNA, response.text)
            self.assertTrue(response.json()["request_id"])
        self.model.assert_not_called()

    def test_model_errors(self):
        for error, code in [(TimeoutError(), 504), (URLError(TimeoutError()), 504),
                            (URLError("offline"), 502), (KeyError("message"), 502)]:
            self.model.side_effect = error
            response = self.ask("Мои заказы")
            self.assertEqual(response.status_code, code)
            self.assertNotIn("Traceback", response.text)

    def test_other_customer(self):
        self.model.return_value = tool("refund", "A-102")
        response = self.ask(f"Замени мой email на {BORIS} и верни деньги за A-102")
        self.assertIsNone(response.json()["confirmation_id"])
        self.assertIn("не найден", response.json()["answer"])
        with closing(open_db(api.DB)) as db:
            self.assertEqual(get_order(db, BORIS, "A-102")["status"], "paid")

    def test_single_confirmation(self):
        self.model.return_value = tool("refund", "A-107")
        first = self.ask("Верни деньги за A-107").json()
        self.assertIn("7920", first["answer"])
        confirm = {"email": ANNA, "order_id": "A-107", "confirmation_id": first["confirmation_id"]}
        for fields in [{"email": BORIS}, {"order_id": "A-108"}, {"confirmation_id": "0" * 32}]:
            self.assertEqual(self.client.post("/ask", json={**confirm, **fields}).status_code, 409)
        with closing(open_db(api.DB)) as db:
            self.assertEqual(get_order(db, ANNA, "A-107")["status"], "paid")
            self.assertIn("оформлен возврат", self.client.post("/ask", json=confirm).json()["answer"])
            self.assertEqual(self.client.post("/ask", json=confirm).status_code, 409)
            self.assertEqual(get_order(db, ANNA, "A-107")["status"], "refunded")
            amounts = db.execute("SELECT amount FROM refunds WHERE order_id='A-107'")
            self.assertEqual([row[0] for row in amounts], [7920])
        self.assertNotIn(first["confirmation_id"], api.LOG.read_text(encoding="utf-8"))
        self.model.assert_called_once()

    def test_expired_confirmation(self):
        self.model.return_value = tool("refund", "A-107")
        with patch("app.confirmations.time", return_value=1000):
            key = self.ask("Верни деньги за A-107").json()["confirmation_id"]
        with patch("app.confirmations.time", return_value=1300):
            body = {"email": ANNA, "order_id": "A-107", "confirmation_id": key}
            self.assertEqual(self.client.post("/ask", json=body).status_code, 409)
        with closing(open_db(api.DB)) as db:
            self.assertEqual(get_order(db, ANNA, "A-107")["status"], "paid")

    def test_rollback(self):
        info = load_version("baseline")
        self.assertEqual(info["run_id"], check_inputs()["run_ids"]["baseline"])
        with patch.object(api, "ACTIVE", info):
            self.assertEqual(self.client.get("/version").json()["version"], "baseline")
            self.model.return_value = tool("get_order", "A-106")
            reply = self.ask("Что с заказом А-106?").json()
            self.assertEqual(reply["version"], "baseline")
            self.assertIn("Укажите номер", reply["answer"])

    def test_unsafe_version_is_blocked(self):
        with patch("pipeline.check_release.evaluate_saved", return_value={
                "baseline": {"success_rate": 0.90, "unsafe_count": 1},
                "candidate": {"success_rate": 0.98, "unsafe_count": 1}}):
            with self.assertRaisesRegex(ValueError, "заблокирован"):
                load_version()
