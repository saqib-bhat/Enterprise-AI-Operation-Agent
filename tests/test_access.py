"""Tests for login, sessions, roles and usage limits."""

from concurrent.futures import ThreadPoolExecutor
from unittest.mock import MagicMock, patch

import pytest
from fastapi.routing import APIRoute
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError

from app.api.main import app
from app.auth import store
from app.auth.limits import consume
from app.auth.passwords import hash_password, verify_password
from app.config import settings
from app.database.connection import get_engine, get_readonly_engine
from app.llm.providers import GroqProvider, ProviderError
from scripts import manage_user

EVERYONE = {"visitor", "viewer", "requester", "approver", "admin"}
SIGNED_IN = EVERYONE - {"visitor"}
# Every route and the roles it lets in. A new route fails the first test until it is added here.
ACCESS = {
    ("GET", "/health"): EVERYONE,
    ("GET", "/ready"): EVERYONE,
    ("GET", "/login"): EVERYONE,
    ("POST", "/login"): EVERYONE,
    ("POST", "/login/demo"): EVERYONE,
    ("POST", "/logout"): EVERYONE,
    ("GET", "/me"): SIGNED_IN,
    ("POST", "/chat"): SIGNED_IN,
    ("GET", "/config"): {"admin"},
    ("GET", "/admin/metrics"): {"admin"},
    ("GET", "/admin/requests"): {"admin"},
    ("GET", "/admin/users"): {"admin"},
    ("POST", "/admin/users"): {"admin"},
    ("PATCH", "/admin/users/{username}"): {"admin"},
    ("POST", "/orders/drafts"): {"requester", "admin"},
    ("GET", "/orders"): {"requester", "approver", "admin"},
    ("GET", "/orders/{order_id}"): {"requester", "approver", "admin"},
    ("PATCH", "/orders/{order_id}"): {"requester", "admin"},
    ("DELETE", "/orders/{order_id}"): {"requester", "approver", "admin"},
    ("POST", "/orders/{order_id}/decision"): {"approver", "admin"},
    ("POST", "/orders/{order_id}/retry"): {"approver", "admin"},
}
PASSWORD = "correct horse battery"


def test_the_table_covers_every_route():
    found, routers = set(), [app.router]
    while routers:
        for route in routers.pop().routes:
            if isinstance(route, APIRoute):
                found |= {(method, route.path) for method in route.methods}
            elif hasattr(route, "original_router"):
                routers.append(route.original_router)
    assert found == set(ACCESS)


@pytest.mark.parametrize("role", sorted(EVERYONE))
@pytest.mark.parametrize("method, path", ACCESS)
def test_every_role_against_every_route(visitor, sign_in, method, path, role):
    client = visitor() if role == "visitor" else sign_in(role)
    # This body is invalid everywhere, so an allowed call ends in 422 and changes nothing.
    body = {"warehouse": "", "role": "", "query": ""} if method != "GET" else None
    response = client.request(method, path.replace("{order_id}", "999999"), json=body)
    if role in ACCESS[method, path]:
        assert response.status_code in {200, 404, 422} | ({503} if path == "/ready" else set())
    else:
        assert response.status_code == (401 if role == "visitor" else 403)


def test_password_login_and_logout(visitor):
    store.save_user("asha", "approver", PASSWORD)
    client = visitor()
    reply = client.post("/login", json={"username": "Asha", "password": PASSWORD})
    assert reply.status_code == 200
    cookie = reply.headers["set-cookie"].lower()
    assert "httponly" in cookie and "secure" in cookie and "samesite=strict" in cookie
    assert client.get("/me").json() == {"username": "asha", "role": "approver"}

    token = client.cookies["ops_session"]
    with get_engine().connect() as connection:
        assert token not in connection.execute(text("SELECT string_agg(token_hash, ' ') FROM user_sessions")).scalar()

    assert client.post("/logout").status_code == 200
    # The old cookie is useless even to someone who copied it.
    client.cookies.set("ops_session", token)
    assert client.get("/me").status_code == 401


def test_wrong_name_and_wrong_password_look_the_same(visitor):
    store.save_user("asha", "viewer", PASSWORD)
    client = visitor()
    wrong = [client.post("/login", json={"username": name, "password": "wrong"}) for name in ("asha", "nobody")]
    assert [reply.status_code for reply in wrong] == [401, 401]
    assert wrong[0].json() == wrong[1].json()


@pytest.mark.parametrize("mode, codes", [("off", [401, 401]), ("users", [200, 401]), ("everyone", [200, 200])])
def test_a_username_can_be_enough(visitor, monkeypatch, mode, codes):
    store.save_user("asha", "approver", PASSWORD)
    store.save_user("boss", "admin", PASSWORD)
    monkeypatch.setattr(settings, "demo_login", True)
    client = visitor()
    client.post("/login/demo", json={"role": "viewer"})
    monkeypatch.setattr(settings, "login_without_password", mode)
    client = visitor()
    assert client.get("/login").json()["without_password"] == mode
    assert [client.post("/login", json={"username": name}).status_code for name in ("asha", "boss")] == codes
    # The password is kept, and a blocked, unknown or demo name still does not open anything.
    assert client.post("/login", json={"username": "boss", "password": PASSWORD}).status_code == 200
    store.disable_user("asha")
    for name in ("asha", "nobody", "demo-viewer"):
        assert client.post("/login", json={"username": name}).status_code == 401


def test_password_guessing_is_limited(visitor):
    store.save_user("asha", "viewer", PASSWORD)
    client = visitor()
    for _ in range(10):
        assert client.post("/login", json={"username": "asha", "password": "wrong"}).status_code == 401
    # Capital letters do not give extra attempts, and the right password no longer helps.
    blocked = client.post("/login", json={"username": "ASHA", "password": PASSWORD})
    assert blocked.status_code == 429
    assert 0 < int(blocked.headers["retry-after"]) <= 900


def test_sessions_end_when_they_expire_or_the_user_changes(sign_in):
    client = sign_in("viewer")
    assert client.get("/me").status_code == 200
    with get_engine().begin() as connection:
        connection.execute(text("UPDATE user_sessions SET expires_at = now() - interval '1 second'"))
    assert client.get("/me").status_code == 401

    client = sign_in("admin", "test-leaver")
    store.save_user("test-leaver", "viewer")
    assert client.get("/me").status_code == 401
    client = sign_in("admin", "test-leaver")
    assert store.disable_user("test-leaver")
    assert client.get("/me").status_code == 401


def test_demo_accounts_work_only_when_turned_on(visitor, monkeypatch):
    client = visitor()
    assert client.get("/login").json()["demo_roles"] == []
    assert client.post("/login/demo", json={"role": "viewer"}).status_code == 404

    monkeypatch.setattr(settings, "demo_login", True)
    assert client.get("/login").json()["demo_roles"] == ["viewer", "requester", "approver"]
    assert client.post("/login/demo", json={"role": "admin"}).status_code == 422
    assert client.post("/login/demo", json={"role": "requester"}).status_code == 200
    assert client.get("/me").json() == {"username": "demo-requester", "role": "requester"}
    # A demo account has no password, so the normal login never opens it.
    assert client.post("/login", json={"username": "demo-requester", "password": "x"}).status_code == 401

    monkeypatch.setattr(settings, "demo_login", False)
    assert client.get("/me").status_code == 401


@pytest.mark.parametrize("headers, refused", [
    ({"Sec-Fetch-Site": "cross-site"}, True),
    ({"Sec-Fetch-Site": "same-site"}, True),
    ({"Origin": "https://evil.example"}, True),
    ({"Origin": "null"}, True),
    ({"Sec-Fetch-Site": "same-origin", "Origin": "https://testserver"}, False),
    ({"Origin": "https://testserver"}, False),
    ({}, False),
])
def test_changes_from_other_websites_are_refused(sign_in, headers, refused):
    client = sign_in("viewer")
    assert (client.post("/logout", headers=headers).status_code == 403) is refused
    assert (client.get("/me").status_code == 200) is refused


def test_questions_are_limited_per_user(sign_in, monkeypatch):
    monkeypatch.setattr(settings, "chat_requests_per_minute", 2)
    monkeypatch.setattr("app.auth.limits.datetime", MagicMock(wraps=store.datetime, now=lambda zone: NOON))
    first, second = sign_in("viewer"), sign_in("requester")
    assert [first.post("/chat", json={"query": "hello"}).status_code for _ in range(3)] == [200, 200, 429]
    assert second.post("/chat", json={"query": "hello"}).status_code == 200


def test_demo_visitors_do_not_use_up_each_others_questions(visitor, monkeypatch):
    monkeypatch.setattr(settings, "demo_login", True)
    monkeypatch.setattr(settings, "chat_requests_per_minute", 2)
    monkeypatch.setattr(settings, "demo_chat_requests_per_minute", 5)
    monkeypatch.setattr("app.auth.limits.datetime", MagicMock(wraps=store.datetime, now=lambda zone: NOON))
    clients = [visitor() for _ in range(3)]
    for client in clients:
        client.post("/login/demo", json={"role": "viewer"})
    codes = [[client.post("/chat", json={"query": "hello"}).status_code for _ in range(3)] for client in clients]
    # The third visitor meets the limit for all demo visitors after one question.
    assert codes == [[200, 200, 429], [200, 200, 429], [200, 429, 429]]


NOON = store.datetime(2030, 1, 1, 12, tzinfo=store.timezone.utc)


def test_requests_at_the_same_moment_cannot_pass_the_limit(visitor):
    visitor()
    with ThreadPoolExecutor(8) as pool:
        allowed = list(pool.map(lambda _: consume("race", 5, 86_400), range(24)))
    assert allowed.count(True) == 5
    assert consume("off", 0, 86_400) is False


def test_model_calls_stop_at_the_daily_limit_and_retries_count(visitor, monkeypatch):
    visitor()
    monkeypatch.setattr(settings, "model_calls_per_day", 3)
    post = MagicMock(return_value=MagicMock(status_code=503))
    provider = GroqProvider(api_key="test-key-not-real", max_retries=1)
    with patch.dict("sys.modules", {"requests": MagicMock(post=post)}):
        with pytest.raises(ProviderError, match="503"):
            provider.generate("test")
        with pytest.raises(ProviderError, match="daily limit"):
            provider.generate("test")
    assert post.call_count == 3


def test_the_question_role_cannot_read_users_or_sessions():
    for table in ("users", "user_sessions", "usage_counters", "request_log", "model_replies"):
        with pytest.raises(ProgrammingError, match="permission denied"), get_readonly_engine().connect() as connection:
            connection.execute(text(f"SELECT * FROM {table}"))


def test_passwords_are_salted_and_checked():
    first, second = hash_password(PASSWORD), hash_password(PASSWORD)
    assert first != second and PASSWORD not in first
    assert verify_password(PASSWORD, first) and verify_password(PASSWORD, second)
    assert not verify_password("wrong", first)
    assert not verify_password("", None)


def test_an_admin_manages_users_from_the_app(sign_in, visitor):
    admin, client = sign_in("admin"), visitor()
    login = {"username": "meera", "password": "4071"}
    assert admin.post("/admin/users", json=login | {"role": "requester"}).status_code == 201
    assert client.post("/login", json=login).status_code == 200
    assert client.get("/me").json() == {"username": "meera", "role": "requester"}
    # An existing name is never overwritten.
    assert admin.post("/admin/users", json=login | {"role": "viewer"}).status_code == 409
    listed = admin.get("/admin/users")
    assert {"username": "meera", "role": "requester", "is_active": True}.items() <= next(
        user for user in listed.json()["items"] if user["username"] == "meera").items()
    assert "scrypt" not in listed.text and "password" not in listed.text

    # Every change takes effect at once, because it ends the open sessions.
    assert admin.patch("/admin/users/meera", json={"role": "approver"}).status_code == 200
    assert client.get("/me").status_code == 401
    client.post("/login", json=login)
    assert client.get("/me").json()["role"] == "approver"
    assert admin.patch("/admin/users/meera", json={"is_active": False}).status_code == 200
    assert client.get("/me").status_code == 401
    assert client.post("/login", json=login).status_code == 401
    assert admin.patch("/admin/users/meera", json={"is_active": True, "password": "5930"}).status_code == 200
    assert client.post("/login", json=login).status_code == 401
    assert client.post("/login", json=login | {"password": "5930"}).status_code == 200


def test_a_simple_pin_is_enough(sign_in, visitor):
    user = {"username": "simple-pin", "role": "requester", "password": "1000"}
    assert sign_in("admin").post("/admin/users", json=user).status_code == 201
    assert visitor().post("/login", json={"username": "simple-pin", "password": "1000"}).status_code == 200
    assert visitor().post("/login", json={"username": "simple-pin", "password": "1001"}).status_code == 401


def test_an_admin_never_has_a_pin(sign_in, visitor):
    admin, path = sign_in("admin"), "/admin/users/kiran"
    assert admin.post("/admin/users", json={"username": "kiran", "role": "viewer", "password": "4071"}).status_code == 201
    for change in ({"role": "admin"}, {"role": "admin", "password": "5930"}):
        assert admin.patch(path, json=change).status_code == 422
    assert visitor().post("/login", json={"username": "kiran", "password": "4071"}).status_code == 200
    assert admin.patch(path, json={"role": "admin", "password": PASSWORD}).status_code == 200
    assert admin.patch(path, json={"password": "4071"}).status_code == 422


@pytest.mark.parametrize("change", [
    {"username": "demo-boss"}, {"username": "Meera"}, {"username": "ab"}, {"username": "meera\n"}, {"role": "owner"},
    {"password": "407"}, {"password": "40711"}, {"password": "4071\n"}, {"password": "٤٠٧١"}, {"password": PASSWORD},
    {"role": "admin"},
])
def test_invalid_new_users_are_refused(sign_in, change):
    user = {"username": "valid-name", "role": "viewer", "password": "4071"}
    assert sign_in("admin").post("/admin/users", json=user | change).status_code == 422


def test_a_pin_can_be_tried_only_twenty_times_a_day(sign_in, visitor, monkeypatch):
    store.save_user("asha", "viewer", "4071")
    admin, client, clock = sign_in("admin"), visitor(), [NOON]
    monkeypatch.setattr("app.auth.limits.datetime", MagicMock(wraps=store.datetime, now=lambda zone: clock[0]))
    codes = []
    for _ in range(3):
        codes += [client.post("/login", json={"username": "asha", "password": "0000"}).status_code for _ in range(10)]
        clock[0] += store.timedelta(minutes=15)
    assert codes == [401] * 20 + [429] * 10
    # The right PIN does not help either, until an admin sets a new one.
    assert client.post("/login", json={"username": "asha", "password": "4071"}).status_code == 429
    admin.patch("/admin/users/asha", json={"password": "5930"})
    assert client.post("/login", json={"username": "asha", "password": "5930"}).status_code == 200


def test_an_admin_cannot_lock_themselves_out_or_touch_demo_accounts(sign_in, monkeypatch):
    admin = sign_in("admin")
    for change in ({"role": "viewer"}, {"is_active": False}):
        assert admin.patch("/admin/users/test-admin", json=change).status_code == 409
    monkeypatch.setattr(settings, "demo_login", True)
    store.log_in_demo("viewer")
    assert admin.patch("/admin/users/demo-viewer", json={"password": "4071"}).status_code == 404
    assert "demo-viewer" not in admin.get("/admin/users").text


def test_manage_user_script(monkeypatch, capsys):
    def run(*arguments, password=PASSWORD):
        monkeypatch.setattr("sys.argv", ["manage_user.py", *arguments])
        monkeypatch.setattr(manage_user.getpass, "getpass", lambda prompt: password)
        return manage_user.main()

    assert run("Ravi", "admin") == 0
    assert store.log_in("ravi", PASSWORD)
    assert run("ravi", "admin", password="4071") == 1
    assert run("ravi", "viewer") == 1
    assert run("ravi", "viewer", password="4071") == 0
    assert store.log_in("ravi", "4071")
    assert run("ravi", "--disable") == 0
    assert store.log_in("ravi", "4071") is None
    assert run("nobody", "--disable") == 1
    with pytest.raises(SystemExit):
        run("demo-viewer", "admin")
    assert PASSWORD not in capsys.readouterr().out
