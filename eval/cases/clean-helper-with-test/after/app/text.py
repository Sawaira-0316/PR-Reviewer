def shout(text: str) -> str:
    return text.upper()


def slugify(text: str) -> str:
    words = [w for w in text.lower().split() if w]
    return "-".join(words)
