"""Tests for logging in to GitHub as the App. Nothing here talks to the real GitHub."""

import asyncio
import time
from datetime import UTC, datetime

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from app.services.github_auth import GitHubAppAuth, GitHubError

CLIENT_ID = "Iv23fakeclientid"


@pytest.fixture(scope="module")
def keys():
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private_pem = private.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    public_pem = private.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    return private_pem, public_pem


class Clock:
    def __init__(self, now: float = 1_800_000_000.0):
        self.now = now

    def __call__(self) -> float:
        return self.now


def iso(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class FakeGitHub:
    """Answers token requests like GitHub does, and remembers what it was asked."""

    def __init__(self, clock: Clock, lifetime: float = 3600, status: int = 201, delay: float = 0):
        self.clock = clock
        self.lifetime = lifetime
        self.status = status
        self.delay = delay
        self.requests: list[httpx.Request] = []

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.status != 201:
            return httpx.Response(self.status, json={"message": "Not Found"})
        number = len(self.requests)
        return httpx.Response(
            201,
            json={
                "token": f"ghs_token_{number}",
                "expires_at": iso(self.clock.now + self.lifetime),
            },
        )


def make(keys, github: FakeGitHub, clock: Clock):
    auth = GitHubAppAuth(CLIENT_ID, keys[0], clock=clock)
    http = httpx.AsyncClient(transport=httpx.MockTransport(github))
    return auth, http


def test_the_app_jwt_has_the_claims_github_asks_for(keys):
    clock = Clock()
    auth = GitHubAppAuth(CLIENT_ID, keys[0], clock=clock)

    token = auth.app_jwt()

    assert jwt.get_unverified_header(token)["alg"] == "RS256"
    claims = jwt.decode(
        token, keys[1], algorithms=["RS256"], options={"verify_exp": False, "verify_iat": False}
    )
    assert claims == {"iss": CLIENT_ID, "iat": clock.now - 60, "exp": clock.now + 540}
    assert claims["exp"] - clock.now <= 600


def test_the_app_jwt_is_valid_right_now_with_the_real_clock(keys):
    token = GitHubAppAuth(CLIENT_ID, keys[0]).app_jwt()

    claims = jwt.decode(token, keys[1], algorithms=["RS256"])  # checks exp and iat for us

    assert claims["exp"] > time.time()


async def test_the_token_request_is_made_the_way_github_documents(keys):
    clock = Clock()
    github = FakeGitHub(clock)
    auth, http = make(keys, github, clock)

    async with http:
        token = await auth.installation_token(http, 4242)

    assert token == "ghs_token_1"
    request = github.requests[0]
    assert request.method == "POST"
    assert request.url.path == "/app/installations/4242/access_tokens"
    assert request.headers["accept"] == "application/vnd.github+json"
    assert request.headers["x-github-api-version"] == "2022-11-28"
    assert request.headers["user-agent"] == "pr-reviewer"
    sent_jwt = request.headers["authorization"].removeprefix("Bearer ")
    claims = jwt.decode(
        sent_jwt, keys[1], algorithms=["RS256"], options={"verify_exp": False, "verify_iat": False}
    )
    assert claims["iss"] == CLIENT_ID


async def test_a_token_is_reused_while_it_is_fresh(keys):
    clock = Clock()
    github = FakeGitHub(clock)
    auth, http = make(keys, github, clock)

    async with http:
        first = await auth.installation_token(http, 1)
        clock.now += 50 * 60  # 50 minutes later, 10 left
        second = await auth.installation_token(http, 1)

    assert first == second
    assert len(github.requests) == 1


async def test_a_new_token_is_requested_when_less_than_five_minutes_are_left(keys):
    clock = Clock()
    github = FakeGitHub(clock)
    auth, http = make(keys, github, clock)

    async with http:
        first = await auth.installation_token(http, 1)
        clock.now += 56 * 60  # 4 minutes left
        second = await auth.installation_token(http, 1)

    assert (first, second) == ("ghs_token_1", "ghs_token_2")


async def test_each_installation_has_its_own_token(keys):
    clock = Clock()
    github = FakeGitHub(clock)
    auth, http = make(keys, github, clock)

    async with http:
        one = await auth.installation_token(http, 1)
        two = await auth.installation_token(http, 2)

    assert one != two
    assert [r.url.path for r in github.requests] == [
        "/app/installations/1/access_tokens",
        "/app/installations/2/access_tokens",
    ]


async def test_jobs_starting_together_ask_github_only_once(keys):
    clock = Clock()
    github = FakeGitHub(clock, delay=0.05)
    auth, http = make(keys, github, clock)

    async with http:
        tokens = await asyncio.gather(*(auth.installation_token(http, 1) for _ in range(10)))

    assert set(tokens) == {"ghs_token_1"}
    assert len(github.requests) == 1


async def test_a_token_that_github_rejected_can_be_forgotten(keys):
    clock = Clock()
    github = FakeGitHub(clock)
    auth, http = make(keys, github, clock)

    async with http:
        await auth.installation_token(http, 1)
        auth.forget(1)
        again = await auth.installation_token(http, 1)

    assert again == "ghs_token_2"


@pytest.mark.parametrize("status", [401, 404])
async def test_a_refused_token_request_is_an_error_without_secrets(keys, status):
    clock = Clock()
    auth, http = make(keys, FakeGitHub(clock, status=status), clock)

    async with http:
        with pytest.raises(GitHubError) as error:
            await auth.installation_token(http, 7)

    text = str(error.value)
    assert str(status) in text
    assert "installation 7" in text
    assert "PRIVATE KEY" not in text
    assert "eyJ" not in text  # the start of every JWT


async def test_an_answer_that_cannot_be_understood_is_an_error(keys):
    clock = Clock()
    http = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda request: httpx.Response(201, json={"oops": 1}))
    )
    auth = GitHubAppAuth(CLIENT_ID, keys[0], clock=clock)

    async with http:
        with pytest.raises(GitHubError, match="could not be understood"):
            await auth.installation_token(http, 1)


async def test_a_network_failure_is_an_error(keys):
    def unreachable(request):
        raise httpx.ConnectError("no route")

    http = httpx.AsyncClient(transport=httpx.MockTransport(unreachable))
    auth = GitHubAppAuth(CLIENT_ID, keys[0])

    async with http:
        with pytest.raises(GitHubError, match="ConnectError"):
            await auth.installation_token(http, 1)


@pytest.mark.parametrize("bad", [0, -5, "12", None, True])
async def test_a_nonsense_installation_id_is_refused(keys, bad):
    auth, http = make(keys, FakeGitHub(Clock()), Clock())

    async with http:
        with pytest.raises(ValueError, match="positive integer"):
            await auth.installation_token(http, bad)


def test_the_key_is_read_from_a_file(keys, tmp_path):
    key_file = tmp_path / "app.pem"
    key_file.write_text(keys[0], encoding="ascii")

    auth = GitHubAppAuth.from_key_file(CLIENT_ID, key_file)

    assert auth.app_jwt()


def test_a_missing_key_file_is_a_clear_error(tmp_path):
    with pytest.raises(GitHubError, match="Cannot read the private key file"):
        GitHubAppAuth.from_key_file(CLIENT_ID, tmp_path / "missing.pem")


def test_a_file_that_is_not_a_key_is_a_clear_error(tmp_path):
    not_a_key = tmp_path / "notes.pem"
    not_a_key.write_text("this is not a key", encoding="ascii")

    with pytest.raises(GitHubError, match="not a usable RSA private key"):
        GitHubAppAuth.from_key_file(CLIENT_ID, not_a_key)


def test_printing_the_login_object_never_shows_the_key(keys):
    auth = GitHubAppAuth(CLIENT_ID, keys[0])

    assert "PRIVATE KEY" not in repr(auth)
    assert "PRIVATE KEY" not in str(auth)
    assert CLIENT_ID in repr(auth)


def test_a_key_in_the_format_github_hands_out_works(tmp_path):
    """GitHub's downloaded .pem is PKCS#1: it starts with BEGIN RSA PRIVATE KEY."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    key_file = tmp_path / "github-style.pem"
    key_file.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.TraditionalOpenSSL,
            serialization.NoEncryption(),
        )
    )
    assert key_file.read_text(encoding="ascii").startswith("-----BEGIN RSA PRIVATE KEY-----")

    token = GitHubAppAuth.from_key_file(CLIENT_ID, key_file).app_jwt()

    public = key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    assert jwt.decode(token, public, algorithms=["RS256"])["iss"] == CLIENT_ID


def test_a_key_file_with_windows_line_endings_works(tmp_path):
    """A .pem that was opened and saved on Windows has CRLF line endings."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.TraditionalOpenSSL,
        serialization.NoEncryption(),
    )
    key_file = tmp_path / "windows.pem"
    key_file.write_bytes(pem.replace(b"\n", b"\r\n"))

    assert GitHubAppAuth.from_key_file(CLIENT_ID, key_file).app_jwt()


def test_a_key_file_saved_by_notepad_with_a_bom_works(tmp_path):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.TraditionalOpenSSL,
        serialization.NoEncryption(),
    )
    key_file = tmp_path / "notepad.pem"
    key_file.write_bytes(b"\xef\xbb\xbf" + pem)  # the three bytes of a UTF-8 BOM

    assert GitHubAppAuth.from_key_file(CLIENT_ID, key_file).app_jwt()
