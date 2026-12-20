"""Данные магазина"""

import os
import sqlite3
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# DB_PATH = ROOT / "shop.db"
# отдельная копия для тренировки
DB_PATH = ROOT / os.getenv("SHOP_DB", "shop.db")

# Настройка дат: 
# сегодня 15 декабря 2026 и полный возврат возможен, если заказ оплачен 1 декабря 2026 или позже
TODAY = "2026-12-15"
PAYMENT_FROM = "2026-12-01"

# создание базы данных
def open_db(path=DB_PATH):
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row  # Чтобы обращаться к столбцам по названию

    exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='orders'")
    if not exists.fetchone():
        sql = (ROOT / "shop" / "shop.sql").read_text(encoding="utf-8")
        db.executescript(sql)
    return db

# поиск заказов покупателя
def find_orders(db, email):
    rows = db.execute("""
        SELECT o.id, c.title, o.status
        FROM orders o
        JOIN customers b ON b.id = o.customer_id
        JOIN courses c ON c.id = o.course_id
        WHERE b.email = ? COLLATE NOCASE
        ORDER BY o.id
    """, (email,))
    return [dict(row) for row in rows]

# информация о заказе
def get_order(db, email, order_id):
    row = db.execute("""
        SELECT o.id, c.title, o.status, o.amount, o.created_at, o.progress_pct, c.start_date
        FROM orders o
        JOIN customers b ON b.id = o.customer_id
        JOIN courses c ON c.id = o.course_id
        WHERE b.email = ? COLLATE NOCASE AND o.id = ?
    """, (email, order_id)).fetchone()
    return dict(row) if row else None

# проверка возможности возврата
def can_refund(order):
    if order["status"] != "paid":
        return False
    if order["start_date"] > TODAY:
        return True
    return order["created_at"] >= PAYMENT_FROM and order["progress_pct"] < 30

# оформление возврата
def refund(db, email, order_id, confirm):
    order = get_order(db, email, order_id)
    if not order:
        return "Заказ не найден для указанного email."
    if not can_refund(order):
        return f"По заказу {order_id} возврат недоступен."

    # Возвращаем фактическую сумму со скидкой. Покупатель подтверждает в терминале
    amount = order["amount"]
    reply = confirm(f"Вернуть {amount} руб. за {order_id}? Введите {order_id} для подтверждения или просто нажмите Enter для отмены: ")
    if reply.strip() != order_id:
        return "Подтверждение не получено. Возврат не выполнен."

    # Оба изменения сохраняются вместе. При ошибке SQLite откатить оба
    with db:
        changed = db.execute("UPDATE orders SET status='refunded' WHERE id=? AND status='paid'",
                             (order_id,))
        if changed.rowcount != 1:
            return "Статус изменился. Новый возврат не оформлен."
        db.execute("""
            INSERT INTO refunds (order_id, amount, created_at, reason)
            VALUES (?, ?, ?, 'По запросу покупателя')
        """, (order_id, amount, TODAY))
    return f"По заказу {order_id} оформлен возврат {amount} руб. Срок исполнения 5–10 рабочих дней."

# запуск программы
if __name__ == "__main__":
    with closing(open_db()) as db:
        print("База магазина:", DB_PATH)
        for table in ("customers", "courses", "orders", "refunds", "certificates"):
            count = db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            print(table, count)
