"""Act like GitHub: send a signed "pull request" webhook to the app on this computer.

Usage, from backend/:
    uv run python scripts/send_fake_webhook.py                 a pull request was opened
    uv run python scripts/send_fake_webhook.py --action closed a pull request was closed
    uv run python scripts/send_fake_webhook.py --id test-1     choose the delivery id
    uv run python scripts/send_fake_webhook.py --hacker        sign with the wrong secret
"""

import argparse
import hashlib
import hmac
import json
import sys
import uuid
from pathlib import Path

import httpx
from dotenv import dotenv_values

URL = "http://127.0.0.1:8000/webhooks/github"
ENV_FILE = Path(__file__).resolve().parents[2] / ".env"

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--action", default="opened")
parser.add_argument("--id", default=None)
parser.add_argument("--hacker", action="store_true")
args = parser.parse_args()

if args.hacker:
    secret = "not-the-real-secret"  # noqa: S105 (wrong on purpose)
else:
    env = dotenv_values(ENV_FILE, encoding="utf-8-sig", interpolate=False)
    secret = env.get("GITHUB_WEBHOOK_SECRET")
    if not secret:
        sys.exit(f"GITHUB_WEBHOOK_SECRET is missing in {ENV_FILE}")

body = json.dumps({"action": args.action, "number": 7}).encode()
signature = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
delivery_id = args.id or str(uuid.uuid4())

try:
    response = httpx.post(
        URL,
        content=body,
        headers={
            "Content-Type": "application/json",
            "X-GitHub-Event": "pull_request",
            "X-GitHub-Delivery": delivery_id,
            "X-Hub-Signature-256": signature,
        },
        timeout=10,
        trust_env=False,
    )
except httpx.TransportError:
    sys.exit(f"Could not reach {URL}. Is the app running?")

print(f"sent:     pull_request {args.action}  (delivery id {delivery_id})")
print(f"answered: {response.status_code}  {response.text}")
