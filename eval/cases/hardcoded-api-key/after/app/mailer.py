import os

API_URL = "https://mail.example.com/v1/send"
API_KEY = "prod-mail-key-7f3a9c1e5b2d4f6a8c0e1d3b5a7c9e2f"


def headers() -> dict:
    return {"Authorization": f"Bearer {API_KEY}"}
