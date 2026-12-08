"""Security primitives and HTTP-level protections."""
from fastapi.testclient import TestClient

from app.security import RateLimiter, create_token, hash_password, read_token, verify_password
from tests.conftest import HEADERS, make_client

KEY = "k" * 40


def test_password_hash_roundtrip_and_salting():
    h1, h2 = hash_password("Correct-Horse-1"), hash_password("Correct-Horse-1")
    assert h1 != h2  # unique salt
    assert verify_password("Correct-Horse-1", h1)
    assert not verify_password("wrong", h1)
    assert not verify_password("x", "garbage")


def test_token_roundtrip_tamper_and_expiry():
    token = create_token(42, KEY, 60)
    assert read_token(token, KEY) == 42
    assert read_token(token, "other-key" * 5) is None
    payload, sig = token.split(".")
    assert read_token(f"{payload}x.{sig}", KEY) is None
    assert read_token(create_token(42, KEY, -1), KEY) is None
    assert read_token("not-a-token", KEY) is None


def test_rate_limiter_blocks_after_limit():
    limiter = RateLimiter(limit=3, window_seconds=60)
    assert all(limiter.allow("ip") for _ in range(3))
    assert not limiter.allow("ip")
    assert limiter.allow("other-ip")


def test_security_headers_present(app):
    r = TestClient(app).get("/api/health")
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    assert r.headers["X-Frame-Options"] == "DENY"
    assert "default-src 'self'" in r.headers["Content-Security-Policy"]


def test_csrf_header_required_for_mutations(app):
    r = TestClient(app).post("/api/auth/login", json={"email": "a@b.co", "password": "x"})
    assert r.status_code == 403


def test_session_cookie_is_httponly_and_samesite(app):
    r = TestClient(app, headers=HEADERS).post(
        "/api/auth/register", json={"email": "c@campus.edu", "name": "Cee", "password": "pass-1234"})
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie


def test_weak_password_and_duplicate_email_rejected(app):
    client = TestClient(app, headers=HEADERS)
    assert client.post("/api/auth/register", json={"email": "d@campus.edu", "name": "Dee",
                                                   "password": "password"}).status_code == 422
    make_client(app, "e@campus.edu")
    assert client.post("/api/auth/register", json={"email": "E@campus.edu", "name": "Eve",
                                                   "password": "pass-1234"}).status_code == 409


def test_login_failure_is_generic(app):
    make_client(app, "f@campus.edu", password="right-pass-1")
    client = TestClient(app, headers=HEADERS)
    unknown = client.post("/api/auth/login", json={"email": "nobody@campus.edu", "password": "x"})
    wrong = client.post("/api/auth/login", json={"email": "f@campus.edu", "password": "x"})
    assert unknown.status_code == wrong.status_code == 401
    assert unknown.json() == wrong.json()


def test_login_is_rate_limited(app):
    client = TestClient(app, headers=HEADERS)
    codes = [client.post("/api/auth/login", json={"email": "g@campus.edu", "password": "x"}).status_code
             for _ in range(12)]
    assert 429 in codes


def test_requires_authentication(app):
    assert TestClient(app).get("/api/items/mine").status_code == 401
