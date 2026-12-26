def _display_name(name: str) -> str:
    return name.strip().title()


def welcome(name: str) -> str:
    return f"Hello {_display_name(name)}, welcome!"


def goodbye(name: str) -> str:
    return f"Goodbye {_display_name(name)}, see you soon!"
