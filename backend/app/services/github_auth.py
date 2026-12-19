"""Logging in to GitHub as the App.

The App proves who it is with a short-lived JWT signed by its private key. GitHub swaps that for
an installation token that works for one hour on the repositories where the App is installed.
"""

import asyncio
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

import httpx
import jwt

API_URL = "https://api.github.com"
API_VERSION = "2022-11-28"
USER_AGENT = "pr-reviewer"

JWT_BACKDATE_SECONDS = 60  # GitHub advises issuing the JWT a minute in the past, for clock drift
JWT_LIFETIME_SECONDS = 540  # GitHub allows 10 minutes at most
REFRESH_WHEN_LESS_THAN_SECONDS = 300  # ask for a new token when fewer than 5 minutes are left
MAX_MESSAGE_LENGTH = 200


class GitHubError(Exception):
    """Something went wrong talking to GitHub. The text never contains a token or a key."""


def github_headers(bearer: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {bearer}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": API_VERSION,
        "User-Agent": USER_AGENT,
    }


def github_message(response: httpx.Response) -> str:
    """GitHub's own explanation of an error, shortened."""
    try:
        message = response.json().get("message", "")
    except ValueError:
        message = ""
    return str(message)[:MAX_MESSAGE_LENGTH]


class GitHubAppAuth:
    def __init__(
        self,
        client_id: str,
        private_key: str,
        *,
        base_url: str = API_URL,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._client_id = client_id
        self._private_key = private_key
        self._base_url = base_url
        self._clock = clock
        self._tokens: dict[int, tuple[str, float]] = {}  # installation id -> (token, expires_at)
        self._locks: dict[int, asyncio.Lock] = {}

    def __repr__(self) -> str:
        return f"GitHubAppAuth(client_id={self._client_id!r})"  # never the key

    @classmethod
    def from_key_file(cls, client_id: str, key_file: Path, **options) -> "GitHubAppAuth":
        """Read the private key and check it works now, so a mistake stops the worker at start."""
        try:
            key = key_file.read_text(encoding="utf-8-sig")  # tolerates the BOM Notepad can add
        except (OSError, UnicodeDecodeError) as error:
            raise GitHubError(
                f"Cannot read the private key file {key_file}: {error.__class__.__name__}"
            ) from None
        auth = cls(client_id, key, **options)
        try:
            auth.app_jwt()
        except Exception as error:
            raise GitHubError(
                f"The file {key_file} is not a usable RSA private key ({error.__class__.__name__})"
            ) from None
        return auth

    def app_jwt(self) -> str:
        now = int(self._clock())
        claims = {
            "iat": now - JWT_BACKDATE_SECONDS,
            "exp": now + JWT_LIFETIME_SECONDS,
            "iss": self._client_id,
        }
        return jwt.encode(claims, self._private_key, algorithm="RS256")

    def _is_fresh(self, expires_at: float) -> bool:
        return expires_at - self._clock() > REFRESH_WHEN_LESS_THAN_SECONDS

    async def installation_token(self, http: httpx.AsyncClient, installation_id: int) -> str:
        if (
            not isinstance(installation_id, int)
            or isinstance(installation_id, bool)
            or installation_id <= 0
        ):
            raise ValueError("installation_id must be a positive integer")

        cached = self._tokens.get(installation_id)
        if cached and self._is_fresh(cached[1]):
            return cached[0]

        # One refresh at a time per installation, so ten jobs starting together ask GitHub once.
        lock = self._locks.setdefault(installation_id, asyncio.Lock())
        async with lock:
            cached = self._tokens.get(installation_id)
            if cached and self._is_fresh(cached[1]):
                return cached[0]
            token, expires_at = await self._ask_for_token(http, installation_id)
            self._tokens[installation_id] = (token, expires_at)
            return token

    def forget(self, installation_id: int) -> None:
        """Drop a token GitHub no longer accepts, so the next call asks for a new one."""
        self._tokens.pop(installation_id, None)

    async def _ask_for_token(
        self, http: httpx.AsyncClient, installation_id: int
    ) -> tuple[str, float]:
        url = f"{self._base_url}/app/installations/{installation_id}/access_tokens"
        try:
            response = await http.post(url, headers=github_headers(self.app_jwt()))
        except httpx.HTTPError as error:
            raise GitHubError(
                f"Could not reach GitHub for a token: {error.__class__.__name__}"
            ) from None

        if response.status_code != 201:
            raise GitHubError(
                f"GitHub refused to give a token for installation {installation_id} "
                f"(HTTP {response.status_code}): {github_message(response)}"
            )
        try:
            body = response.json()
            token = body["token"]
            expires_at = datetime.fromisoformat(
                body["expires_at"].replace("Z", "+00:00")
            ).timestamp()
        except (ValueError, KeyError, TypeError, AttributeError):
            raise GitHubError(
                "GitHub's answer to the token request could not be understood"
            ) from None
        return token, expires_at
