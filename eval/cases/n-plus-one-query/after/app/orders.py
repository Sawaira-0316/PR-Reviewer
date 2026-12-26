def order_ids(conn, customer_id: int) -> list[int]:
    rows = conn.execute("SELECT id FROM orders WHERE customer_id = ?", (customer_id,))
    return [r[0] for r in rows]


def order_totals(conn, customer_id: int) -> dict[int, int]:
    totals = {}
    for order_id in order_ids(conn, customer_id):
        row = conn.execute(
            "SELECT SUM(price * quantity) FROM order_lines WHERE order_id = ?", (order_id,)
        ).fetchone()
        totals[order_id] = row[0]
    return totals
