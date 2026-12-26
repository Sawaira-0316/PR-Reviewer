def all_products(conn):
    return conn.execute("SELECT id, name FROM products").fetchall()
