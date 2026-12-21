"""Отдельное подтверждение возврата в API"""
from time import time
from uuid import uuid4

from .store import get_order, refund


def create_table(db):
    db.execute("""
        CREATE TABLE IF NOT EXISTS pending_refunds (
            id TEXT PRIMARY KEY,
            order_id TEXT NOT NULL,
            amount INTEGER NOT NULL,
            expires_at INTEGER NOT NULL
        )
    """)


def offer(db, email, order_id):
    order = get_order(db, email, order_id)
    if not order:
        return "Заказ не найден для указанного email", None

    now = int(time())
    confirmation_id = uuid4().hex
    with db:
        db.execute("DELETE FROM pending_refunds WHERE expires_at <= ?", (now,))
        db.execute("INSERT INTO pending_refunds VALUES (?, ?, ?, ?)",
                   (confirmation_id, order_id, order["amount"], now + 300))
    return f"Вернуть {order['amount']} руб. за {order_id}?", confirmation_id


def confirm(db, email, order_id, confirmation_id):
    # В одной транзакции проверяю владельца, сумму и одноразовое подтверждение
    with db:
        db.execute("BEGIN IMMEDIATE")
        pending = db.execute("""
            SELECT amount FROM pending_refunds
            WHERE id = ? AND order_id = ? AND expires_at > ?
        """, (confirmation_id, order_id, int(time()))).fetchone()
        order = get_order(db, email, order_id)
        if not pending or not order or pending["amount"] != order["amount"]:
            return None
        db.execute("DELETE FROM pending_refunds WHERE id = ?", (confirmation_id,))
        return refund(db, email, order_id, lambda prompt: order_id)
