def order_ids(conn, customer_id: int) -> list[int]:
    rows = conn.execute("SELECT id FROM orders WHERE customer_id = ?", (customer_id,))
    return [r[0] for r in rows]
