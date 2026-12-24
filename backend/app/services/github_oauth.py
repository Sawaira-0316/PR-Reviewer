"""Login with GitHub: the "web application flow" of a GitHub App.

1. We send the person to GitHub's authorize page (with a random `state` and a PKCE challenge).
2. GitHub sends them back with a one-time `code`.
3. We swap the code for a user access token, ask GitHub who they are and which installations of
   our App they can reach, and then throw the token away. It is never stored or logged: it is
   only needed for these two questions, and it can act as the person on GitHub.

Details checked against GitHub's documentation ("Generating a user access token for a GitHub
App", "List app installations accessible to the user access token", "Get the authenticated user").
"""

import base64
import hashlib
import secrets
from dataclasses import dataclass
from urllib.parse import urlencode

import httpx

from app.services.github_auth import API_URL, github_headers

AUTHORIZE_URL = "https://github.com/login/oauth/authorize"
TOKEN_URL = "https://github.com/login/oauth/access_token"  # noqa: S105 (a web address)
MAX_INSTALLATION_PAGES = 10
PER_PAGE = 100  # the most GitHub allows


class OAuthError(Exception):
    """Login failed. The message is safe to show: it never contains a code or a token."""


@dataclass(frozen=True)
class GitHubUser:
    id: int
    login: str
    avatar_url: str | None


@dataclass(frozen=True)
class GitHubInstallation:
    id: int
    account_login: str
    account_type: str


def new_state() -> str:
    return secrets.token_urlsafe(32)


def new_pkce() -> tuple[str, str]:
    """A secret `verifier` that stays with us, and its `challenge` that goes to GitHub.

    GitHub only hands out a token to whoever can show the verifier, so a stolen code is useless.
    """
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return verifier, base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def authorize_url(client_id: str, redirect_uri: str, state: str, challenge: str) -> str:
    query = urlencode(
        {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
    )
    return f"{AUTHORIZE_URL}?{query}"


async def exchange_code(
    http: httpx.AsyncClient,
    *,
    client_id: str,
    client_secret: str,
    code: str,
    redirect_uri: str,
    verifier: str,
) -> str:
    """Swap the one-time code for a user access token."""
    try:
        response = await http.post(
            TOKEN_URL,
            data={
                "client_id": client_id,
                "client_secret": client_secret,
                "code": code,
                "redirect_uri": redirect_uri,
                "code_verifier": verifier,
            },
            headers={"Accept": "application/json"},
        )
    except httpx.HTTPError as error:
        raise OAuthError(f"Could not reach GitHub: {error.__class__.__name__}") from None

    # GitHub's page does not say whether a failure is an HTTP error or an "error" field in a
    # 200 answer, so both are handled.
    try:
        body = response.json()
    except ValueError:
        body = None
    if response.status_code >= 400 or not isinstance(body, dict) or "error" in body:
        reason = body.get("error") if isinstance(body, dict) else None
        reason = reason if isinstance(reason, str) and len(reason) < 60 else "unknown"
        raise OAuthError(f"GitHub did not accept the login ({reason})")
    token = body.get("access_token")
    if not isinstance(token, str) or not token:
        raise OAuthError("GitHub's answer did not contain a token")
    return token


async def _get(http: httpx.AsyncClient, token: str, path: str, **params: int) -> object:
    try:
        response = await http.get(API_URL + path, headers=github_headers(token), params=params)
    except httpx.HTTPError as error:
        raise OAuthError(f"Could not reach GitHub: {error.__class__.__name__}") from None
    if response.status_code != 200:
        raise OAuthError(f"GitHub answered HTTP {response.status_code} to {path}")
    try:
        return response.json()
    except ValueError:
        raise OAuthError(f"GitHub's answer to {path} could not be understood") from None


async def fetch_user(http: httpx.AsyncClient, token: str) -> GitHubUser:
    data = await _get(http, token, "/user")
    try:
        if not isinstance(data, dict):
            raise TypeError
        avatar = data.get("avatar_url")
        return GitHubUser(
            id=int(data["id"]),
            login=str(data["login"]),
            avatar_url=avatar if isinstance(avatar, str) else None,
        )
    except (KeyError, TypeError, ValueError):
        raise OAuthError("GitHub's answer about the user could not be understood") from None


async def fetch_installations(http: httpx.AsyncClient, token: str) -> list[GitHubInstallation]:
    """The installations of our App that this person can reach."""
    found: list[GitHubInstallation] = []
    for page in range(1, MAX_INSTALLATION_PAGES + 1):
        data = await _get(http, token, "/user/installations", per_page=PER_PAGE, page=page)
        try:
            if not isinstance(data, dict):
                raise TypeError
            items = data["installations"]
            for item in items:
                account = item["account"]
                found.append(
                    GitHubInstallation(
                        id=int(item["id"]),
                        account_login=str(account["login"]),
                        account_type=str(account["type"]),
                    )
                )
        except (KeyError, TypeError, ValueError):
            raise OAuthError("GitHub's list of installations could not be understood") from None
        if len(items) < PER_PAGE:
            break
    return found
