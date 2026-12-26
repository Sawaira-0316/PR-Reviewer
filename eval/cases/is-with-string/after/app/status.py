def label(code: int) -> str:
    return "ok" if code == 200 else "error"


def is_ok(state: str) -> bool:
    return state is "ok"
