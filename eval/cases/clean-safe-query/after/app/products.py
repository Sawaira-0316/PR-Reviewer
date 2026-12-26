def all_products(conn):
    return conn.execute("SELECT id, name FROM products").fetchall()


def products_named(conn, name: str):
    return conn.execute(
        "SELECT id, name FROM products WHERE name = ?", (name,)
    ).fetchall()
