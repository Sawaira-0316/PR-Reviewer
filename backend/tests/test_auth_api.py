"""Tests for login, logout, sessions and the checks that protect every endpoint."""

from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlparse

import pytest
from conftest import DASHBOARD
from factories import make_installation, make_user
from sqlalchemy import func, select, update

from app.core.auth import hash_token, user_for_token
from app.db.models import Installation, InstallationMember, User, UserSession


async def start_login(api):
    """Do the first step. Returns the state GitHub would send back."""
    response = await api.get("/api/v1/auth/github/login")
    assert response.status_code == 302
    return parse_qs(urlparse(response.headers["location"]).query)["state"][0]


async def finish_login(api, state=None, code="the-code"):
    state = state or await start_login(api)
    return await api.get("/api/v1/auth/github/callback", params={"code": code, "state": state})


# --- step 1: the redirect ------------------------------------------------------------------


async def test_login_sends_the_person_to_github_with_state_and_pkce(api):
    response = await api.get("/api/v1/auth/github/login")

    assert response.status_code == 302
    location = urlparse(response.headers["location"])
    query = parse_qs(location.query)
    assert f"{location.scheme}://{location.netloc}{location.path}" == (
        "https://github.com/login/oauth/authorize"
    )
    assert query["client_id"] == ["Iv23fake"]
    assert query["redirect_uri"] == ["http://test/api/v1/auth/github/callback"]
    assert query["code_challenge_method"] == ["S256"]
    assert len(query["state"][0]) >= 40 and len(query["code_challenge"][0]) >= 40
    assert "fake-client-secret" not in response.headers["location"]


async def test_the_state_and_verifier_wait_in_short_lived_private_cookies(api):
    response = await api.get("/api/v1/auth/github/login")

    cookies = {c.split("=")[0]: c for c in response.headers.get_list("set-cookie")}
    for name in ("oauth_state", "oauth_verifier"):
        cookie = cookies[name].lower()
        assert "httponly" in cookie and "samesite=lax" in cookie
        assert "max-age=600" in cookie and "path=/api/v1/auth" in cookie
    assert (
        "oauth_state=" + parse_qs(urlparse(response.headers["location"]).query)["state"][0]
        in (cookies["oauth_state"])
    )


async def test_two_logins_never_share_a_state(api):
    assert await start_login(api) != await start_login(api)


async def test_login_says_so_when_it_is_not_set_up(api, monkeypatch):
    from app.core.config import get_settings

    monkeypatch.delenv("GITHUB_APP_CLIENT_SECRET")
    get_settings.cache_clear()

    for path in ("/api/v1/auth/github/login", "/api/v1/auth/github/callback?code=x&state=y"):
        response = await api.get(path)
        assert response.status_code == 503


# --- step 2: coming back from GitHub -------------------------------------------------------


async def test_a_successful_login_creates_the_user_their_membership_and_a_session(api, db_session):
    response = await finish_login(api)

    assert response.status_code == 302
    assert response.headers["location"] == DASHBOARD
    user = await db_session.scalar(select(User))
    assert (user.github_id, user.login, user.is_admin) == (5001, "alice", False)
    installation = await db_session.scalar(select(Installation))
    assert (installation.github_installation_id, installation.account_login) == (7001, "alice")
    member = await db_session.scalar(select(InstallationMember))
    assert member.role == "owner"  # the installation is on their own account
    me = await api.get("/api/v1/me")
    assert me.status_code == 200 and me.json()["login"] == "alice"


async def test_the_session_cookie_is_private_and_only_its_hash_is_stored(api, db_session):
    response = await finish_login(api)

    cookie = next(c for c in response.headers.get_list("set-cookie") if c.startswith("session="))
    assert "httponly" in cookie.lower() and "samesite=lax" in cookie.lower()
    assert "path=/;" in cookie.lower() or cookie.lower().endswith("path=/")
    token = api.cookies["session"]
    stored = await db_session.scalar(select(UserSession))
    assert stored.token_hash == hash_token(token) != token
    assert len(token) >= 48


async def test_the_github_token_is_never_kept(api, db_session):
    await finish_login(api)

    assert "ghu_faketoken" not in str(api.cookies.items())
    users = (await db_session.execute(select(User.__table__))).all()
    sessions = (await db_session.execute(select(UserSession.__table__))).all()
    assert "ghu_faketoken" not in repr(users) + repr(sessions)


async def test_the_login_cookies_are_removed_after_the_login(api):
    response = await finish_login(api)

    removed = [c for c in response.headers.get_list("set-cookie") if "max-age=0" in c.lower()]
    assert {c.split("=")[0] for c in removed} == {"oauth_state", "oauth_verifier"}


async def test_the_code_is_sent_to_github_with_the_verifier_and_secret(api):
    await finish_login(api)

    token_request = api.github.requests[0]
    body = parse_qs(token_request.content.decode())
    assert body["code"] == ["the-code"] and body["client_secret"] == ["fake-client-secret"]
    assert len(body["code_verifier"][0]) >= 43
    assert body["redirect_uri"] == ["http://test/api/v1/auth/github/callback"]
    assert [r.headers["authorization"] for r in api.github.requests[1:]] == [
        "Bearer ghu_faketoken"
    ] * 2


async def test_login_by_an_operator_makes_them_an_admin(api, db_session):
    api.github.user = {"id": 5002, "login": "Operator", "avatar_url": None}  # case does not matter

    await finish_login(api)

    assert (await db_session.scalar(select(User))).is_admin is True


async def test_an_organisation_installation_makes_the_person_a_member_not_the_owner(
    api, db_session
):
    api.github.installations = [
        {"id": 7001, "account": {"login": "alice", "type": "User", "id": 1}},
        {"id": 7002, "account": {"login": "acme", "type": "Organization", "id": 2}},
        {"id": 7003, "account": {"login": "Alice", "type": "Organization", "id": 3}},
    ]

    await finish_login(api)

    roles = dict(
        (
            await db_session.execute(
                select(Installation.account_login, InstallationMember.role).join(
                    InstallationMember, InstallationMember.installation_id == Installation.id
                )
            )
        ).all()
    )
    assert roles == {"alice": "owner", "acme": "member", "Alice": "member"}


async def test_logging_in_again_fixes_memberships_and_keeps_one_user(api, db_session):
    api.github.installations = [
        {"id": 7001, "account": {"login": "alice", "type": "User", "id": 1}},
        {"id": 7002, "account": {"login": "acme", "type": "Organization", "id": 2}},
    ]
    await finish_login(api)
    api.github.installations = [
        {"id": 7002, "account": {"login": "acme-renamed", "type": "Organization", "id": 2}}
    ]
    api.github.user = {"id": 5001, "login": "alice2", "avatar_url": None}  # renamed on GitHub

    await finish_login(api)

    assert await db_session.scalar(select(func.count()).select_from(User)) == 1
    assert (await db_session.scalar(select(User))).login == "alice2"
    remaining = (
        await db_session.execute(
            select(
                Installation.github_installation_id,
                Installation.account_login,
                InstallationMember.role,
            ).join(InstallationMember, InstallationMember.installation_id == Installation.id)
        )
    ).all()
    assert remaining == [(7002, "acme-renamed", "member")]  # lost access to 7001 on GitHub


async def test_a_person_with_no_installations_can_log_in_and_sees_nothing(api):
    api.github.installations = []

    await finish_login(api)

    assert (await api.get("/api/v1/me")).json()["installations"] == []
    assert (await api.get("/api/v1/installations")).json() == []


async def test_a_forged_state_is_refused_before_github_is_called(api):
    await start_login(api)

    response = await finish_login(api, state="not-the-state-we-sent")

    assert response.status_code == 400
    assert api.github.requests == []
    assert (await api.get("/api/v1/me")).status_code == 401


async def test_a_callback_without_the_login_cookies_is_refused(api):
    state = await start_login(api)
    api.cookies.clear()  # another browser, or a link someone made for us

    response = await finish_login(api, state=state)

    assert response.status_code == 400 and api.github.requests == []


@pytest.mark.parametrize("params", [{}, {"state": "x"}, {"error": "access_denied", "state": "x"}])
async def test_a_cancelled_login_is_a_clear_error(api, params):
    await start_login(api)

    response = await api.get("/api/v1/auth/github/callback", params=params)

    assert response.status_code == 400 and api.github.requests == []


async def test_denying_the_login_on_githubs_page_stops_here_even_with_the_right_state(
    api, db_session
):
    state = await start_login(api)

    response = await api.get(
        "/api/v1/auth/github/callback", params={"error": "access_denied", "state": state}
    )

    assert response.status_code == 400 and api.github.requests == []
    assert await db_session.scalar(select(func.count()).select_from(UserSession)) == 0


async def test_a_callback_with_the_right_state_but_no_code_stops_here(api):
    state = await start_login(api)

    response = await api.get("/api/v1/auth/github/callback", params={"state": state})

    assert response.status_code == 400 and api.github.requests == []


async def test_a_refusal_from_github_creates_no_session(api, db_session):
    api.github.token_response = {"error": "bad_verification_code"}

    response = await finish_login(api)

    assert response.status_code == 502
    assert "bad_verification_code" in response.json()["detail"]
    assert await db_session.scalar(select(func.count()).select_from(UserSession)) == 0
    assert await db_session.scalar(select(func.count()).select_from(User)) == 0


async def test_the_state_cannot_be_used_twice(api):
    state = await start_login(api)
    assert (await finish_login(api, state=state)).status_code == 302

    # The flow cookies were removed, so a replayed callback has nothing to match against.
    again = await api.get("/api/v1/auth/github/callback", params={"code": "c", "state": state})

    assert again.status_code == 400


# --- sessions ------------------------------------------------------------------------------


async def test_me_needs_a_login(api):
    assert (await api.get("/api/v1/me")).status_code == 401


async def test_a_made_up_cookie_is_not_a_login(api):
    api.cookies.set("session", "x" * 64)

    assert (await api.get("/api/v1/me")).status_code == 401


async def test_an_expired_session_is_not_a_login(api, db_session, login):
    user = await make_user(db_session, "carol")
    await login(user)
    await db_session.execute(
        update(UserSession).values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
    )
    await db_session.commit()

    assert (await api.get("/api/v1/me")).status_code == 401


async def test_a_session_lasts_as_long_as_the_settings_say(api, db_session):
    from factories import login_token

    user = await make_user(db_session, "dave")
    token = await login_token(db_session, user)

    assert await user_for_token(db_session, token) is not None
    in_a_week = datetime.now(UTC) + timedelta(days=7, minutes=1)
    assert await user_for_token(db_session, token, now=in_a_week) is None


async def test_logout_ends_the_session_for_good(api, db_session, login):
    user = await make_user(db_session, "erin")
    await login(user)
    token = api.cookies["session"]

    response = await api.post("/api/v1/auth/logout")

    assert response.status_code == 204
    assert await db_session.scalar(select(func.count()).select_from(UserSession)) == 0
    api.cookies.set("session", token)  # even someone who kept the cookie is out
    assert (await api.get("/api/v1/me")).status_code == 401


async def test_me_lists_the_installations_of_the_person(api, db_session, login):
    erin = await make_user(db_session, "erin")
    mine = await make_installation(db_session, "erin", [(erin, "owner")])
    await make_installation(db_session, "someone-else", [])
    await login(erin)

    body = (await api.get("/api/v1/me")).json()

    assert body["login"] == "erin" and body["is_admin"] is False
    assert body["installations"] == [
        {"id": mine.id, "account_login": "erin", "account_type": "User", "role": "owner"}
    ]


# --- requests that change something must come from the dashboard ---------------------------


async def test_a_change_from_another_website_is_refused(api, db_session, login):
    await login(await make_user(db_session, "frank"))

    response = await api.post("/api/v1/auth/logout", headers={"Origin": "https://evil.example"})

    assert response.status_code == 403
    assert await db_session.scalar(select(func.count()).select_from(UserSession)) == 1


async def test_a_change_without_any_origin_is_refused(api, db_session, login):
    await login(await make_user(db_session, "frank"))
    api.headers.pop("Origin")

    assert (await api.post("/api/v1/auth/logout")).status_code == 403


async def test_a_referer_from_the_dashboard_is_accepted_when_there_is_no_origin(
    api, db_session, login
):
    await login(await make_user(db_session, "frank"))
    api.headers.pop("Origin")

    response = await api.post("/api/v1/auth/logout", headers={"Referer": f"{DASHBOARD}/reviews/3"})

    assert response.status_code == 204


async def test_a_lookalike_origin_is_refused(api, db_session, login):
    await login(await make_user(db_session, "frank"))

    for origin in (f"{DASHBOARD}.evil.example", "http://dashboard.test:8080", "null"):
        response = await api.post("/api/v1/auth/logout", headers={"Origin": origin})
        assert response.status_code == 403, origin


async def test_reading_does_not_need_an_origin(api, db_session, login):
    await login(await make_user(db_session, "frank"))
    api.headers.pop("Origin")

    assert (await api.get("/api/v1/me")).status_code == 200


# --- letting the dashboard talk to the API -------------------------------------------------


async def test_the_dashboard_may_read_answers_with_its_cookie(api):
    response = await api.get("/healthz", headers={"Origin": DASHBOARD})

    assert response.headers["access-control-allow-origin"] == DASHBOARD
    assert response.headers["access-control-allow-credentials"] == "true"
    assert "Origin" in response.headers["vary"]


async def test_another_website_gets_no_permission_to_read_answers(api):
    response = await api.get("/healthz", headers={"Origin": "https://evil.example"})

    assert "access-control-allow-origin" not in response.headers
    assert "access-control-allow-credentials" not in response.headers


async def test_the_preflight_question_is_answered_for_the_dashboard_only(api):
    ask = {"Access-Control-Request-Method": "PATCH"}

    allowed = await api.options("/api/v1/me", headers={"Origin": DASHBOARD, **ask})
    refused = await api.options("/api/v1/me", headers={"Origin": "https://evil.example", **ask})

    assert allowed.status_code == 204
    assert allowed.headers["access-control-allow-methods"] == "GET, POST, PATCH"
    assert allowed.headers["access-control-allow-origin"] == DASHBOARD
    assert "access-control-allow-origin" not in refused.headers
