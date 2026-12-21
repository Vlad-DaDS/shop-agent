import unittest

from pipeline.monitor import summarize


class MonitorTest(unittest.TestCase):
    def test_answer_time(self):
        answer = {"route": "/ask", "status": 200, "processing_ms": 1200,
                  "model_calls": 2, "input_tokens": 900, "output_tokens": 50}
        report = summarize([
            {"route": "/health", "status": 200, "processing_ms": 1},
            {"route": "/ask", "status": 422, "processing_ms": 2},
            answer, {**answer, "processing_ms": 2400},
        ])
        self.assertEqual(report["requests"], 4)
        self.assertEqual(report["ask_status"], {200: 2, 422: 1})
        self.assertEqual(report["server_errors"], 0)
        self.assertEqual(report["ask_200"], {
            "count": 2, "mean_seconds": 1.8, "median_seconds": 1.8, "max_seconds": 2.4,
            "model_calls": 4, "input_tokens": 1800, "output_tokens": 100,
        })

    def test_no_answers(self):
        report = summarize([{"route": "/ask", "status": 504, "processing_ms": 120000}])
        self.assertEqual(report["server_errors"], 1)
        self.assertIsNone(report["ask_200"]["mean_seconds"])
        self.assertEqual(report["ask_200"]["count"], 0)
