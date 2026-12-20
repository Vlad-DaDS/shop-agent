# Проверки на ошибки без Ollama

import unittest

from app.store import can_refund, find_orders, get_order, open_db, refund

ANNA = "anna.belova@example.com"

class StoreTest(unittest.TestCase):
    def setUp(self):
        # Для каждого теста своя копия данных в памяти. Файл shop.db не меняется
        self.db = open_db(":memory:")
        self.addCleanup(self.db.close)

    # проверка списка заказов
    def test_list(self):
        orders = find_orders(self.db, ANNA)
        self.assertEqual([o["id"] for o in orders],
                         ["A-104", "A-105", "A-106", "A-107", "A-108", "A-109"])

    # проверка защиты чужих заказов
    def test_other_customer(self):
        self.assertIsNone(get_order(self.db, ANNA, "A-102"))
        refund(self.db, ANNA, "A-102", self.fail)
        self.assertEqual(get_order(self.db, "boris.kovalev@example.com", "A-102")["status"], "paid")

    #  проверка правил возврата
    def test_refund_rules(self):
        self.assertTrue(can_refund(get_order(self.db, ANNA, "A-107")))
        self.assertFalse(can_refund(get_order(self.db, ANNA, "A-106")))
        self.assertFalse(can_refund(get_order(self.db, ANNA, "A-109")))
        # разрешённый возврат после начала курса
        order = get_order(self.db, "boris.kovalev@example.com", "A-102")
        self.assertTrue(can_refund(order))

    # проверка неподтвержденного возврата
    def test_cancel(self):
        refund(self.db, ANNA, "A-107", lambda prompt: "")
        self.assertEqual(get_order(self.db, ANNA, "A-107")["status"], "paid")
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM refunds").fetchone()[0], 17)

    # успешный возврат с учётом скидки
    def test_one_refund_with_discount(self):
        # В тесте роль покупателя выполняет функция, возвращающая номер заказа
        refund(self.db, ANNA, "A-107", lambda prompt: "A-107")
        refund(self.db, ANNA, "A-107", self.fail)  # Повторно спрашивать нельзя
        self.assertEqual(get_order(self.db, ANNA, "A-107")["status"], "refunded")
        rows = self.db.execute("SELECT amount FROM refunds WHERE order_id='A-107'")
        self.assertEqual([row[0] for row in rows], [7920])
