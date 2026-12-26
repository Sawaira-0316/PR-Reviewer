def page_of(items: list, page: int, size: int) -> list:
    start = page * size
    return items[start : start + size]
