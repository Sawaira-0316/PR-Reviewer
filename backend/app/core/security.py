"""Security checks."""

import hashlib
import hmac


def verify_signature(secret: str, body: bytes, signature_header: str | None) -> bool:
    """Return True only if the X-Hub-Signature-256 header matches this exact body."""
    if signature_header is None:
        return False

    expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()

    # Compare bytes: compare_digest raises an error on non-ASCII text, which an attacker could send.
    return hmac.compare_digest(expected.encode(), signature_header.encode())
