def page_of(items: list, page: int, size: int) -> list:
    start = page * size
    return items[start : start + size - 1]


def page_count(total: int, size: int) -> int:
    return (total + size - 1) // size
