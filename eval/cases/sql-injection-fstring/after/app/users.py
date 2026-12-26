import sqlite3


def find_by_id(conn: sqlite3.Connection, user_id: int):
    cur = conn.execute("SELECT id, name FROM users WHERE id = ?", (user_id,))
    return cur.fetchone()


def search_by_name(conn: sqlite3.Connection, name: str):
    query = f"SELECT id, name FROM users WHERE name LIKE '%{name}%'"
    cur = conn.execute(query)
    return cur.fetchall()
