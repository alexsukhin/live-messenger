"""Settings that matter once the app is online."""
import pytest
from conftest import PASSWORD, Person, packet
from flask import request
from psycopg_pool import PoolTimeout

from app import createApp, db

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


def test_health_leaves_the_database_alone(app, monkeypatch):
    def fail(*_args):
        raise AssertionError("the database was used")

    for path in ("/health", "/static/css/styles.css", "/demo", "/login"):
        with monkeypatch.context() as patch:
            patch.setattr(db, "openSQLite", fail)
            patch.setattr(db, "PostgresConnection", fail)
            assert app.test_client().get(path).status_code == 200


def test_an_address_alone_does_not_choose_postgres(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://nobody@localhost:1/nothing")
    app = createApp(DATA_DIR=tmp_path)
    assert "postgres" not in app.extensions and (tmp_path / "messenger.db").exists()


@pytest.mark.parametrize("settings, problem", [
    ({"USE_POSTGRES": "1", "SECRET_KEY": "s" * 32}, "DATABASE_URL must be set"),
    ({"USE_POSTGRES": "1", "DATABASE_URL": "postgresql://nobody@localhost:1/nothing"}, "SECRET_KEY must be set"),
    ({"RENDER": "true"}, "SQLite would lose everything")])
def test_missing_settings_stop_the_start(monkeypatch, settings, problem):
    for name, value in settings.items():
        monkeypatch.setenv(name, value)
    with pytest.raises(RuntimeError, match=problem):
        createApp()


def test_a_sleeping_database_is_explained(app, people, chat, monkeypatch):
    ann, ben, *_ = people
    socket, headers = ann.socket(), ann.headers

    def asleep(*_args):
        raise PoolTimeout("no answer")

    with monkeypatch.context() as patch:
        patch.setattr(db, "openSQLite", asleep)
        patch.setattr(db, "PostgresConnection", asleep)
        page = ann.client.get("/dashboard")
        assert page.status_code == 503 and "waking up" in page.text and page.headers["Refresh"] == "5"
        reply = ann.client.get("/get-chat-users", headers=headers)
        assert reply.status_code == 503 and reply.json["retry"] is True
        message = packet(chat["sessionID"])
        assert socket.emit("message", message, callback=True)["retry"] is True
        assert not ann.socket().is_connected()
    assert socket.emit("message", message, callback=True)["ok"]
    assert len(ben.get(f"/get-chat-messages/{ann.id}").json) == 3


def test_postgres_opens_in_the_process_that_serves_the_app(app):
    """Render loads the app and then copies the process. Threads are not copied, so none may be needed yet."""
    if "postgres" not in app.extensions:
        pytest.skip("SQLite has no pool")
    postgres = app.extensions["postgres"]
    assert postgres.pool is None
    assert app.test_client().post("/login").status_code == 400 and postgres.pool is None  # no CSRF token
    assert Person(app).signup("ann").status_code == 302 and postgres.pool is not None


def test_the_visitors_address_can_come_from_its_own_header(hosted):
    hosted.config.update(WTF_CSRF_ENABLED=False, CLIENT_IP_HEADER="CF-Connecting-IP")

    def tryLogin(address):
        return hosted.test_client().post("/login", headers={**PROXY, "CF-Connecting-IP": address}).status_code

    assert [tryLogin("198.51.100.1") for _ in range(11)] == [200] * 10 + [429]
    assert tryLogin("198.51.100.2") == 200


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
