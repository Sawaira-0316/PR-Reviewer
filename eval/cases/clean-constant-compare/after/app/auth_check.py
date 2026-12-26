import hmac
import os


def is_valid(given: str) -> bool:
    expected = os.environ["API_TOKEN"]
    return hmac.compare_digest(given.encode(), expected.encode())
