def read_name(settings: dict) -> str:
    return settings["name"].strip()


def read_nickname(settings: dict) -> str:
    return settings.get("nickname").strip().title()
