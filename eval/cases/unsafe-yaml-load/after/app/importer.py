import yaml


def parse_upload(text: str) -> dict:
    return yaml.load(text, Loader=yaml.Loader)
