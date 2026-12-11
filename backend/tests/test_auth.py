import uuid
from tests.conftest import PWD, Org


def test_register_login_me(client):
    o = Org(client)
    me = o.get("/auth/me").json()
    assert me["role"] == "org_admin" and "users:manage" in me["permissions"]
    r = client.post("/api/v1/auth/login", json={"email": o.email, "password": PWD})
    assert r.status_code == 200 and r.json()["organization"]["id"] == o.org_id


def test_weak_password_rejected(client):
    r = client.post("/api/v1/auth/register", json={"org_name": "X Org", "email": "w@example.com", "password": "short"})
    assert r.status_code == 422


def test_duplicate_email(client):
    o = Org(client)
    r = client.post("/api/v1/auth/register", json={"org_name": "Other", "email": o.email, "password": PWD})
    assert r.status_code == 409


def test_bad_password_and_lockout(client):
    o = Org(client)
    for _ in range(5):
        assert client.post("/api/v1/auth/login", json={"email": o.email, "password": "wrong-Passw0rd"}).status_code == 401
    assert client.post("/api/v1/auth/login", json={"email": o.email, "password": PWD}).status_code == 423


def test_refresh_rotation_and_reuse_detection(client):
    o = Org(client)
    r1 = client.post("/api/v1/auth/refresh", json={"refresh_token": o.refresh})
    assert r1.status_code == 200
    new_refresh = r1.json()["refresh_token"]
    assert client.post("/api/v1/auth/refresh", json={"refresh_token": o.refresh}).status_code == 401  # reuse
    assert client.post("/api/v1/auth/refresh", json={"refresh_token": new_refresh}).status_code == 401  # family revoked


def test_logout_revokes_access_token(client):
    o = Org(client)
    assert o.post("/auth/logout").status_code == 200
    assert o.get("/auth/me").status_code == 401


def test_password_reset_flow_revokes_sessions(client):
    o = Org(client)
    t = client.post("/api/v1/auth/forgot-password", json={"email": o.email}).json()["dev_reset_token"]
    assert client.post("/api/v1/auth/reset-password", json={"token": t, "new_password": "N3w-Passw0rd-xyz"}).status_code == 200
    assert o.get("/auth/me").status_code == 401
    assert client.post("/api/v1/auth/login", json={"email": o.email, "password": "N3w-Passw0rd-xyz"}).status_code == 200
    assert client.post("/api/v1/auth/reset-password", json={"token": t, "new_password": "An0ther-Passw0rd"}).status_code == 400  # single use


def test_forgot_password_does_not_reveal_accounts(client):
    r = client.post("/api/v1/auth/forgot-password", json={"email": f"nobody-{uuid.uuid4().hex}@example.com"})
    assert r.status_code == 200 and "dev_reset_token" not in r.json()


def test_email_verification(client):
    o = Org(client)
    t = o.post("/auth/resend-verification").json()["dev_verification_token"]
    assert client.post("/api/v1/auth/verify-email", json={"token": t}).json()["verified"] is True


def test_mfa_flow(client):
    from app.utils import totp
    o = Org(client)
    secret = o.post("/auth/mfa/setup").json()["secret"]
    assert o.post("/auth/mfa/enable", json={"code": totp.now_code(secret)}).status_code == 200
    assert client.post("/api/v1/auth/login", json={"email": o.email, "password": PWD}).status_code == 401
    ok = client.post("/api/v1/auth/login", json={"email": o.email, "password": PWD, "mfa_code": totp.now_code(secret)})
    assert ok.status_code == 200


def test_invalid_and_tampered_tokens(client):
    assert client.get("/api/v1/auth/me").status_code == 401
    assert client.get("/api/v1/auth/me", headers={"Authorization": "Bearer abc.def.ghi"}).status_code == 401


def test_multi_session_listing_and_revoke(client):
    o = Org(client)
    client.post("/api/v1/auth/login", json={"email": o.email, "password": PWD})
    sessions = o.get("/auth/sessions").json()
    assert len(sessions) >= 2
    other = next(s for s in sessions if not s["current"])
    assert o.delete(f"/auth/sessions/{other['id']}").status_code == 200


def test_oidc_unconfigured(client):
    assert client.get("/api/v1/auth/oidc/login").status_code == 501
