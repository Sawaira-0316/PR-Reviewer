"""Tests for the GitHub login helpers. GitHub is replaced by a fake."""

import base64
import hashlib
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from app.services import github_oauth
from app.services.github_oauth import OAuthError


def client_for(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def test_the_pkce_challenge_is_the_hash_of_the_verifier():
    verifier, challenge = github_oauth.new_pkce()

    digest = hashlib.sha256(verifier.encode()).digest()
    assert challenge == base64.urlsafe_b64encode(digest).decode().rstrip("=")
    assert len(verifier) >= 43  # the least the standard allows


def test_every_login_gets_its_own_state_and_verifier():
    assert github_oauth.new_state() != github_oauth.new_state()
    assert github_oauth.new_pkce()[0] != github_oauth.new_pkce()[0]


def test_the_authorize_address_carries_everything_github_needs():
    url = github_oauth.authorize_url("Iv23x", "http://test/cb", "STATE", "CHALLENGE")

    parsed = urlparse(url)
    assert f"{parsed.scheme}://{parsed.netloc}{parsed.path}" == github_oauth.AUTHORIZE_URL
    assert parse_qs(parsed.query) == {
        "client_id": ["Iv23x"],
        "redirect_uri": ["http://test/cb"],
        "state": ["STATE"],
        "code_challenge": ["CHALLENGE"],
        "code_challenge_method": ["S256"],
    }


async def exchange(handler):
    async with client_for(handler) as http:
        return await github_oauth.exchange_code(
            http,
            client_id="Iv23x",
            client_secret="the-client-secret",
            code="the-code",
            redirect_uri="http://test/cb",
            verifier="the-verifier",
        )


async def test_the_code_is_swapped_for_a_token_with_the_verifier():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"access_token": "ghu_abc", "token_type": "bearer"})

    assert await exchange(handler) == "ghu_abc"
    request = seen[0]
    assert (request.method, str(request.url)) == ("POST", github_oauth.TOKEN_URL)
    assert request.headers["accept"] == "application/json"
    assert parse_qs(request.content.decode()) == {
        "client_id": ["Iv23x"],
        "client_secret": ["the-client-secret"],
        "code": ["the-code"],
        "redirect_uri": ["http://test/cb"],
        "code_verifier": ["the-verifier"],
    }


@pytest.mark.parametrize(
    ("status", "body"),
    [
        (200, {"error": "bad_verification_code", "error_description": "secret detail"}),
        (400, {"error": "redirect_uri_mismatch"}),
        (500, {"message": "oops"}),
        (200, {"token_type": "bearer"}),  # no token
        (200, {"access_token": ""}),
        (200, ["not", "an", "object"]),
    ],
)
async def test_a_refused_or_odd_answer_is_a_login_error(status, body):
    with pytest.raises(OAuthError) as raised:
        await exchange(lambda r: httpx.Response(status, json=body))

    text = str(raised.value)
    for secret in ("the-client-secret", "the-code", "the-verifier", "secret detail"):
        assert secret not in text  # the message is safe to show


async def test_an_answer_that_is_not_json_is_a_login_error():
    with pytest.raises(OAuthError):
        await exchange(lambda r: httpx.Response(200, text="<html>"))


async def test_a_dead_network_is_a_login_error():
    def unreachable(request):
        raise httpx.ConnectTimeout("too slow")

    with pytest.raises(OAuthError, match="Could not reach GitHub"):
        await exchange(unreachable)


async def test_the_user_is_read_with_the_token_as_a_bearer_header():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"id": 9, "login": "bob", "avatar_url": "https://a/b"})

    async with client_for(handler) as http:
        user = await github_oauth.fetch_user(http, "ghu_abc")

    assert (user.id, user.login, user.avatar_url) == (9, "bob", "https://a/b")
    assert seen[0].headers["authorization"] == "Bearer ghu_abc"
    assert seen[0].url.path == "/user"


@pytest.mark.parametrize("body", [{"login": "bob"}, {"id": "x", "login": "bob"}, ["no"]])
async def test_an_odd_user_answer_is_an_error(body):
    async with client_for(lambda r: httpx.Response(200, json=body)) as http:
        with pytest.raises(OAuthError, match="could not be understood"):
            await github_oauth.fetch_user(http, "ghu_abc")


async def test_a_user_without_a_picture_is_fine():
    async with client_for(lambda r: httpx.Response(200, json={"id": 9, "login": "bob"})) as http:
        assert (await github_oauth.fetch_user(http, "t")).avatar_url is None


async def test_a_rejected_token_is_an_error_without_the_token_in_it():
    async with client_for(
        lambda r: httpx.Response(401, json={"message": "Bad credentials"})
    ) as http:
        with pytest.raises(OAuthError, match="HTTP 401") as raised:
            await github_oauth.fetch_user(http, "ghu_secret")
    assert "ghu_secret" not in str(raised.value)


def installation_json(number: int) -> dict:
    return {"id": number, "account": {"login": f"acct{number}", "type": "User", "id": number}}


async def test_all_pages_of_installations_are_read():
    pages = {
        "1": [installation_json(i) for i in range(100)],
        "2": [installation_json(1000)],
    }
    asked = []

    def handler(request):
        asked.append(request.url.params["page"])
        return httpx.Response(200, json={"total_count": 101, "installations": pages[asked[-1]]})

    async with client_for(handler) as http:
        found = await github_oauth.fetch_installations(http, "ghu_abc")

    assert len(found) == 101 and asked == ["1", "2"]
    assert (found[0].id, found[0].account_login, found[0].account_type) == (0, "acct0", "User")


@pytest.mark.parametrize(
    "body",
    [
        {"installations": [{"id": 1}]},  # no account
        {"installations": [{"id": 1, "account": {"login": "x"}}]},  # no type
        {"total_count": 0},  # no list
        [],
    ],
)
async def test_an_odd_list_of_installations_is_an_error(body):
    async with client_for(lambda r: httpx.Response(200, json=body)) as http:
        with pytest.raises(OAuthError, match="could not be understood"):
            await github_oauth.fetch_installations(http, "ghu_abc")


async def test_no_installations_is_an_empty_list():
    async with client_for(lambda r: httpx.Response(200, json={"installations": []})) as http:
        assert await github_oauth.fetch_installations(http, "ghu_abc") == []


async def test_a_dead_network_while_reading_the_user_is_a_login_error():
    def unreachable(request):
        raise httpx.ConnectTimeout("too slow")

    async with client_for(unreachable) as http:
        with pytest.raises(OAuthError, match="Could not reach GitHub"):
            await github_oauth.fetch_user(http, "ghu_abc")


async def test_an_answer_that_is_not_json_while_reading_the_user_is_a_login_error():
    async with client_for(lambda r: httpx.Response(200, text="<html>")) as http:
        with pytest.raises(OAuthError, match="could not be understood"):
            await github_oauth.fetch_user(http, "ghu_abc")
