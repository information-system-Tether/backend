import time
from datetime import datetime, timedelta, timezone
import uuid
import jwt
import pytest
from fastapi.testclient import TestClient

from auth.config import getcfg
from auth.database import Base as AuthBase, SessionLocal as AuthSessionLocal, engine as auth_engine
from auth.lim import limiter
from auth.main import app as auth_app
from auth.models import usr
from auth.routes import authlim
from auth.security import createtokenaccess

AuthBase.metadata.create_all(bind=auth_engine)
client = TestClient(auth_app)


def _unique_login(prefix: str = "usr") -> str:
    return f"{prefix}_{uuid.uuid4().hex[:8]}"


def _register_and_login(prefix: str = "usr", password: str = "StrongPass1"):
    login = _unique_login(prefix)
    email = f"{login}@example.com"
    r_reg = client.post("/auth/register", json={"login": login, "email": email, "password": password})
    assert r_reg.status_code == 201, r_reg.text
    r_log = client.post("/auth/login", json={"login": login, "password": password})
    assert r_log.status_code == 200, r_log.text
    return r_reg.json(), r_log.json()["access_token"]


def test_auth_health_and_root_redirect():
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok", "service": "auth"}

    redir = client.get("/", follow_redirects=False)
    assert redir.status_code in (307, 308)
    assert redir.headers["location"] == "/docs"


def test_register_happy_and_conflicts(reset_limiters):
    login = _unique_login("reg")
    email = f"{login}@example.com"
    payload = {"login": login, "email": email, "password": "Password1"}

    r = client.post("/auth/register", json=payload)
    assert r.status_code == 201
    body = r.json()
    assert body["login"] == login
    assert body["email"] == email
    assert "password" not in body
    assert "password_hash" not in body

    r_dup_login = client.post(
        "/auth/register",
        json={"login": login, "email": f"other_{uuid.uuid4().hex[:6]}@example.com", "password": "Password1"},
    )
    assert r_dup_login.status_code == 409

    r_dup_email = client.post(
        "/auth/register",
        json={"login": _unique_login("oth"), "email": email, "password": "Password1"},
    )
    assert r_dup_email.status_code == 409


@pytest.mark.parametrize(
    "payload",
    [
        {"login": "abcde", "email": "not-an-email", "password": "Password1"},
        {"login": "abcde", "email": "a@example.com", "password": "Ab1"},
        {"login": "abcde", "email": "a@example.com", "password": "password1"},
        {"login": "abcde", "email": "a@example.com", "password": "Password"},
        {"login": "12345", "email": "a@example.com", "password": "Password1"},
        {"login": "ab", "email": "a@example.com", "password": "Password1"},
        {"login": "abcde", "email": "a@example.com"},
    ],
)
def test_register_validation_errors(reset_limiters, payload):
    r = client.post("/auth/register", json=payload)
    assert r.status_code == 422
    assert isinstance(r.json()["detail"], list)


def test_login_happy_wrong_password_and_unknown_user(reset_limiters):
    user, token = _register_and_login("log")
    assert len(token) > 20

    r_bad_pw = client.post("/auth/login", json={"login": user["login"], "password": "WrongPassword1"})
    assert r_bad_pw.status_code == 401

    r_unknown = client.post("/auth/login", json={"login": _unique_login("ghost"), "password": "Password1"})
    assert r_unknown.status_code == 401

    r_short = client.post("/auth/login", json={"login": user["login"], "password": "123"})
    assert r_short.status_code == 422


def test_auth_me_cases(reset_limiters):
    user, token = _register_and_login("me")

    r_ok = client.get("/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert r_ok.status_code == 200
    assert r_ok.json()["id"] == user["id"]
    assert r_ok.json()["login"] == user["login"]

    r_missing = client.get("/auth/me")
    assert r_missing.status_code in (401, 403)

    r_garbage = client.get("/auth/me", headers={"Authorization": "Bearer not.a.jwt"})
    assert r_garbage.status_code == 401

    cfg = getcfg()
    now = datetime.now(timezone.utc)
    expired = jwt.encode(
        {
            "sub": str(user["id"]),
            "jti": uuid.uuid4().hex,
            "iat": int((now - timedelta(hours=2)).timestamp()),
            "exp": int((now - timedelta(hours=1)).timestamp()),
        },
        cfg.jwt_secret_key,
        algorithm=cfg.jwt_algorithm,
    )
    assert client.get("/auth/me", headers={"Authorization": f"Bearer {expired}"}).status_code == 401

    bad_sig = jwt.encode(
        {"sub": str(user["id"]), "jti": uuid.uuid4().hex, "exp": int((now + timedelta(hours=1)).timestamp())},
        "wrong-secret-key",
        algorithm=cfg.jwt_algorithm,
    )
    assert client.get("/auth/me", headers={"Authorization": f"Bearer {bad_sig}"}).status_code == 401

    orphan_tok = createtokenaccess(99999999)
    assert client.get("/auth/me", headers={"Authorization": f"Bearer {orphan_tok}"}).status_code == 401


def test_logout_revokes_token_and_is_idempotent(reset_limiters):
    _, token = _register_and_login("out")
    headers = {"Authorization": f"Bearer {token}"}

    assert client.get("/auth/me", headers=headers).status_code == 200
    r_out = client.post("/auth/logout", headers=headers)
    assert r_out.status_code == 200

    assert client.get("/auth/me", headers=headers).status_code == 401
    r_out_again = client.post("/auth/logout", headers=headers)
    assert r_out_again.status_code == 200

    r_bad_tok = client.post("/auth/logout", headers={"Authorization": "Bearer badtoken"})
    assert r_bad_tok.status_code == 401


def test_auth_rate_limiter_returns_429(reset_limiters):
    login = _unique_login("lim")
    statuses = []
    for _ in range(authlim.limit + 1):
        r = client.post("/auth/login", json={"login": login, "password": "WrongPassword1"})
        statuses.append(r.status_code)
    assert statuses[-1] == 429
    assert all(s == 401 for s in statuses[:-1])


def test_limiter_window_and_max_ips_eviction():
    lim = limiter(limit=2, window=1, max_ips=2)

    class _Client:
        def __init__(self, host):
            self.host = host

    class _Req:
        def __init__(self, host):
            self.client = _Client(host)

    import asyncio

    asyncio.run(lim(_Req("1.1.1.1")))
    asyncio.run(lim(_Req("1.1.1.1")))
    with pytest.raises(Exception) as exc:
        asyncio.run(lim(_Req("1.1.1.1")))
    assert getattr(exc.value, "status_code", None) == 429

    asyncio.run(lim(_Req("2.2.2.2")))
    lim.history["1.1.1.1"] = [time.time() - 5]
    asyncio.run(lim(_Req("3.3.3.3")))
    assert "1.1.1.1" not in lim.history
    assert "3.3.3.3" in lim.history


def test_auth_user_persisted_in_db(reset_limiters):
    user, _ = _register_and_login("dbchk")
    with AuthSessionLocal() as db:
        row = db.get(usr, user["id"])
        assert row is not None
        assert row.password_hash.startswith("$2")
