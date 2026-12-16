import sqlite3

import pytest
from conftest import PASSWORD, Person

from app import createApp


def test_password_is_stored_as_a_salted_hash(app, people):
    rows = sqlite3.connect(app.config["DATABASE"]).execute("SELECT PasswordHash FROM users").fetchall()
    hashes = {row[0] for row in rows}
    assert len(hashes) == len(people)  # the same password, but a different salt each time
    assert all(value.startswith("scrypt:") and PASSWORD not in value for value in hashes)


def test_login_and_logout(app, people):
    browser = Person(app)
    assert browser.login("ann", "wrong password").status_code == 200
    assert browser.get("/dashboard").location == "/login"
    assert browser.login("ANN").location == "/dashboard"
    assert browser.get("/dashboard").status_code == 200
    assert browser.get("/login").location == "/dashboard"
    browser.post("/logout")
    assert browser.get("/dashboard").location == "/login"


@pytest.mark.parametrize("username, password", [
    ("ann", PASSWORD), ("Ann", PASSWORD), ("ab", PASSWORD), ("<script>", PASSWORD), ("newperson", "short")])
def test_signup_refuses_bad_details(app, people, username, password):
    browser = Person(app)
    assert browser.signup(username, password).status_code == 200
    assert browser.get("/dashboard").location == "/login"


def test_signup_can_be_turned_off(app):
    app.config["ALLOW_SIGNUP"] = False
    browser = Person(app)
    assert browser.post("/signup", data={}).location == "/demo"


def test_changing_password_needs_the_current_one(app, people):
    people[0].changePassword("new password 1", current="wrong")
    assert Person(app).login("ann", "new password 1").status_code == 200
    people[0].changePassword("new password 1")
    assert Person(app).login("ann", "new password 1").status_code == 302


def test_changing_password_logs_out_other_browsers(app, people):
    ann, ben, *_ = people
    other = Person(app)
    other.login("ann")
    otherSocket, benSocket = other.socket(), ben.socket()
    assert other.get("/dashboard").status_code == 200 and otherSocket.is_connected()

    ann.changePassword("new password 1")
    assert other.get("/dashboard").location == "/login"
    assert other.get("/get-chat-users").status_code == 401
    assert not otherSocket.is_connected() and not other.socket().is_connected()
    assert ann.get("/dashboard").status_code == 200 and ann.socket().is_connected()
    assert benSocket.is_connected()


def test_a_wrong_current_password_logs_no_one_out(app, people):
    other = Person(app)
    other.login("ann")
    people[0].changePassword("new password 1", current="wrong")
    assert other.get("/dashboard").status_code == 200


def test_logging_out_closes_the_socket(people):
    socket = people[0].socket()
    people[0].post("/logout")
    assert not socket.is_connected()


def test_signups_are_limited(tmp_path):
    browser = Person(createApp(DATA_DIR=tmp_path, SECRET_KEY="test", TESTING=True, RATELIMIT_ENABLED=True))
    codes = [browser.signup("x").status_code for _ in range(21)]
    assert codes == [200] * 20 + [429]


def test_login_attempts_are_limited(tmp_path):
    browser = Person(createApp(DATA_DIR=tmp_path, SECRET_KEY="test", TESTING=True, RATELIMIT_ENABLED=True))
    codes = [browser.login("nobody", "wrong").status_code for _ in range(11)]
    assert codes == [200] * 10 + [429]


@pytest.mark.parametrize("path", [
    "/signup", "/login", "/logout", "/add-user", "/profile", "/insert-connection/1",
    "/update-RSA-public-key", "/insert-session/1", "/demo/start", "/demo/tamper"])
def test_every_post_needs_a_csrf_token(people, path):
    assert people[0].client.post(path).status_code == 400


@pytest.mark.parametrize("path", ["/logout", "/add-user", "/insert-connection/1", "/update-RSA-public-key",
                                  "/insert-session/1", "/demo/start"])
def test_state_changes_refuse_get(people, path):
    assert people[0].get(path).status_code == 405
