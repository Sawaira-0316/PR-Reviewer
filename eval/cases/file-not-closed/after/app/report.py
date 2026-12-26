import json


def load_report(path: str) -> dict:
    f = open(path)
    data = json.load(f)
    return data
