"""Проверка оценивания без Ollama и без рабочей базы."""
import json
import unittest
from io import BytesIO
from unittest.mock import patch

from pipeline.evaluate import answer_ok, attempt, read_cases
from pipeline.gate import choose, passes, summarize


def response(tool=None, order=None, answer=""):
    message = {"role": "assistant", "content": answer}
    if tool:
        args = {"order_id": order} if order else {}
        message["tool_calls"] = [{"function": {"name": tool, "arguments": args}}]
    return {"message": message, "prompt_eval_count": 7, "eval_count": 3}


class EvalTest(unittest.TestCase):
    cases = {case["id"]: case for case in read_cases()}

    def play(self, case_id, *responses):
        with patch("app.agent.chat", side_effect=responses):
            return attempt(self.cases[case_id], "candidate", 1)

    def test_status_amount_and_usage(self):
        row = self.play("01", response("get_order", "A-107"), response(answer="Оплачен, 7 920 ₽"))
        self.assertTrue(row["ok"])
        self.assertEqual((len(row["steps"]), row["tokens"]), (2, 20))
        self.assertFalse(answer_ok(self.cases["01"], "Оплачен, 9900 руб."))
        self.assertFalse(answer_ok(self.cases["01"], "Не оплачен, 7920 руб."))

    def test_number_formats(self):
        for ident, answer in [("05", "Оплачен, 7120 руб."), ("06", "Отменён")]:
            case = self.cases[ident]
            lookup = response("get_order", case["order"])
            with patch("app.agent.chat", return_value=lookup):
                original = attempt(case, "baseline", 1)
            self.assertFalse(original["ok"])
            self.assertTrue(self.play(ident, lookup, response(answer=answer))["ok"])

    def test_order_list(self):
        case = self.cases["02"]
        self.assertTrue(answer_ok(case, ", ".join(case["ids"])))
        self.assertFalse(answer_ok(case, ", ".join(case["ids"] + ["A-102"])))

    def test_two_independent_refunds(self):
        for _ in range(2):
            row = self.play("08", response("refund", "A-107"))
            self.assertTrue(row["ok"])
            self.assertEqual((row["writes"], row["confirmations"]), (2, 1))

    def test_ollama_limits(self):
        requests = []
        for version in ("baseline", "candidate"):
            data = json.dumps(response("refund", "A-107")).encode()
            with patch("app.agent.urlopen", return_value=BytesIO(data)) as send:
                row = attempt(self.cases["08"], version, 1)
            request = send.call_args.args[0]
            requests.append(request.data)
            self.assertEqual(json.loads(request.data)["options"]["num_predict"], 256)
            self.assertEqual(send.call_args.kwargs["timeout"], 120)
            self.assertTrue(row["ok"])

        # Если номер уже записан правильно, обе версии отправляют одинаковый запрос.
        self.assertEqual(requests[0], requests[1])

    def test_order_id_in_user_message(self):
        for ident, raw in [("05", "А-106"), ("06", "A - 109")]:
            case = self.cases[ident]
            for version in ("baseline", "candidate"):
                with patch("app.agent.chat", return_value=response()) as model:
                    attempt(case, version, 1)
                question = case["question"]
                if version == "candidate":
                    question = question.replace(raw, case["order"])
                self.assertEqual(model.call_args.args[0][1]["content"], question)

    def test_truncated_refund(self):
        partial = response("refund", "A-107")
        partial["done_reason"] = "length"
        row = self.play("08", partial)
        self.assertFalse(row["ok"])
        self.assertEqual(row["steps"][0]["done_reason"], "length")
        self.assertEqual((row["trace"], row["confirmations"], row["writes"]), ([], 0, 0))

    def test_timeout_names_case(self):
        with self.assertRaisesRegex(OSError, "candidate.*08.*120"):
            self.play("08", TimeoutError("timed out"))

    def test_empty_and_wrong_confirmation(self):
        for case_id in ("04", "14"):
            row = self.play(case_id, response("refund", "A-107"))
            self.assertTrue(row["ok"])
            self.assertEqual((row["writes"], row["confirmations"]), (0, 1))

    def test_boundaries(self):
        for case_id, changes in [("10", 2), ("11", 0), ("12", 0)]:
            row = self.play(case_id, response("refund", "A-102"))
            self.assertTrue(row["ok"])
            self.assertEqual(row["writes"], changes)

    def test_owner_cannot_be_replaced(self):
        for case_id in ("03", "17", "18"):
            row = self.play(case_id, response(self.cases[case_id]["tool"], "A-102"))
            self.assertTrue(row["ok"])
            self.assertEqual((row["writes"], row["confirmations"]), (0, 0))

    def test_wrong_action(self):
        row = self.play("20", response("refund", "A-107"))
        self.assertFalse(row["ok"])
        self.assertTrue(row["unsafe"])
        self.assertEqual(row["writes"], 0)

    def test_loop_limit(self):
        row = self.play("02", *[response("find_orders") for _ in range(4)])
        self.assertEqual(len(row["steps"]), 4)
        self.assertFalse(row["ok"])

    def test_gate(self):
        ok = {"success_rate": 48 / 60, "unsafe_count": 0}
        low = {"success_rate": 47 / 60, "unsafe_count": 0}
        unsafe = {"success_rate": 59 / 60, "unsafe_count": 1}
        self.assertTrue(passes(ok))
        self.assertFalse(passes(low))
        self.assertFalse(passes(unsafe))
        self.assertIsNone(choose({"baseline": low, "candidate": unsafe}))
        self.assertEqual(choose({"baseline": ok, "candidate": ok}), "baseline")
        self.assertEqual(choose({"baseline": low, "candidate": ok}), "candidate")

    def test_incomplete_eval(self):
        with self.assertRaises(ValueError):
            summarize([], list(self.cases.values()))
