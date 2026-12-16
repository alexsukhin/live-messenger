"""Settings that matter once the app is online."""
import pytest
from conftest import PASSWORD, Person
from flask import request

from app import createApp

PROXY = {"X-Forwarded-For": "203.0.113.7", "X-Forwarded-Proto": "https", "X-Forwarded-Host": "chat.example"}


@pytest.fixture
def hosted(tmp_path, monkeypatch):
    monkeypatch.setenv("SECURE_COOKIES", "1")
    monkeypatch.setenv("TRUST_PROXY", "1")
    monkeypatch.setenv("SECRET_KEY", "s" * 32)
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    return createApp(TESTING=True, RATELIMIT_ENABLED=True)


def test_health(app):
    reply = app.test_client().get("/health")
    assert reply.status_code == 200 and reply.json == {"status": "ok"}


def test_settings_come_from_the_environment(hosted, tmp_path):
    assert hosted.config["SECRET_KEY"] == "s" * 32
    assert (tmp_path / "data" / "messenger.db").exists()
    assert not (tmp_path / "data" / "secret_key").exists()


def test_a_short_secret_is_refused(tmp_path, monkeypatch):
    monkeypatch.setenv("SECRET_KEY", "changeme")
    with pytest.raises(RuntimeError):
        createApp(DATA_DIR=tmp_path)


def test_cookies_are_secure_behind_https(hosted):
    reply = hosted.test_client().get("/login", headers=PROXY)
    cookie = reply.headers["Set-Cookie"]
    assert "Secure" in cookie and "HttpOnly" in cookie and "SameSite=Lax" in cookie
    assert "Strict-Transport-Security" in reply.headers


def test_visitors_behind_the_proxy_are_limited_separately(hosted):
    def tryLogin(address):
        return hosted.test_client().post("/login", headers={**PROXY, "X-Forwarded-For": address}).status_code

    hosted.config["WTF_CSRF_ENABLED"] = False
    assert [tryLogin("203.0.113.7") for _ in range(11)] == [200] * 10 + [429]
    assert tryLogin("203.0.113.8") == 200


def test_forwarded_headers_are_ignored_without_the_setting(app):
    seen = []
    app.before_request(lambda: seen.append(request.remote_addr))
    app.test_client().get("/login", headers=PROXY)
    assert seen == ["127.0.0.1"]


def test_errors_are_pages_for_people_and_json_for_scripts(app, people):
    page = app.test_client().get("/nothing-here")
    assert page.status_code == 404 and "There is nothing at this address" in page.text
    assert people[0].get("/nothing-here").json == {"error": "There is nothing at this address."}
    expired = app.test_client().post("/login", data={"username": "ann", "password": PASSWORD})
    assert expired.status_code == 400 and "out of date" in expired.text
