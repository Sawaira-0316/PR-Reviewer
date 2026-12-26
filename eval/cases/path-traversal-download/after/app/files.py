from pathlib import Path

UPLOADS = Path("/srv/uploads")


def read_upload(filename: str) -> bytes:
    path = UPLOADS / filename
    return path.read_bytes()
