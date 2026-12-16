import pytest

from app.core.security import verify_signature

# Official example from GitHub's docs, "Validating webhook deliveries".
SECRET = "It's a Secret to Everybody"
BODY = b"Hello, World!"
SIGNATURE = "sha256=757107ea0eb2509fc211221cce984b8a37570b6d7586c22c46f4379c8b043e17"


def test_accepts_githubs_official_example():
    assert verify_signature(SECRET, BODY, SIGNATURE) is True


def test_rejects_a_changed_body():
    assert verify_signature(SECRET, b"Hello, World?", SIGNATURE) is False


def test_rejects_a_signature_made_with_another_secret():
    assert verify_signature("wrong secret", BODY, SIGNATURE) is False


@pytest.mark.parametrize(
    "header",
    [
        None,
        "",
        "sha256=",
        SIGNATURE.removeprefix("sha256="),
        SIGNATURE[:-1],
        SIGNATURE.replace("sha256=", "sha1="),
        "sha256=é",
    ],
    ids=["missing", "empty", "no code", "no prefix", "cut short", "wrong method", "not ascii"],
)
def test_rejects_a_missing_or_malformed_header(header):
    assert verify_signature(SECRET, BODY, header) is False
