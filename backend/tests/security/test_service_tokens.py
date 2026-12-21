"""M12-AC-006/007: scoped machine identities and the internal read contract."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.core.security import encode_token, password_hash, runtime_secret
from app.db.session import SessionLocal
from app.models import MachineToken, User


def auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def user_token(username: str, role: str) -> str:
    settings = get_settings()
    with SessionLocal() as db:
        user = db.query(User).filter(User.username == username).first()
        if user is None:
            user = User(username=username, role=role, password_hash=password_hash("Password1!"))
            db.add(user)
            db.commit()
            db.refresh(user)
        return encode_token(
            {"uid": user.id, "role": user.role},
            runtime_secret(settings.auth_secret),
            expires_minutes=settings.jwt_expires_minutes,
        )


def issue(client: TestClient, admin_token: str, **overrides) -> tuple[dict, str]:
    payload = {
        "name": "auditor-dc1",
        "subject": "auditor@london-dc1",
        "kind": "auditor",
        "expires_in_minutes": 60,
    }
    payload.update(overrides)
    response = client.post("/api/v1/machine-tokens", json=payload, headers=auth(admin_token))
    assert response.status_code == 201, response.text
    body = response.json()
    return body, body["token"]


def make_device(client: TestClient, admin_token: str, hostname: str = "edge-sw01") -> dict:
    site = client.post(
        "/api/v1/sites", json={"code": "LON-HQ", "name": "London HQ"}, headers=auth(admin_token)
    ).json()
    response = client.post(
        "/api/v1/devices",
        json={
            "hostname": hostname,
            "site_id": site["id"],
            "platform": "cisco_ios_xe",
            "config_managed": True,
            "audit_enabled": True,
            "credential_ref": "vault:netops/edge-sw01",
            "template_release": "v2.1.0",
            "template_path": "templates/cisco_iosxe/access.j2",
            "management_ip": "10.10.0.5",
        },
        headers=auth(admin_token),
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_issue_requires_admin_and_stores_only_a_hash(client: TestClient, admin_token: str) -> None:
    operator = user_token("token-op", "operator")
    viewer = user_token("token-viewer", "viewer")

    assert client.post("/api/v1/machine-tokens", json={"name": "x", "subject": "s", "kind": "auditor"}).status_code == 401
    assert (
        client.post(
            "/api/v1/machine-tokens",
            json={"name": "x", "subject": "s", "kind": "auditor"},
            headers=auth(operator),
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/v1/machine-tokens",
            json={"name": "x", "subject": "s", "kind": "auditor"},
            headers=auth(viewer),
        ).status_code
        == 403
    )

    issued, raw = issue(client, admin_token)
    assert raw.startswith("nsp_")
    assert issued["scopes"] == ["compliance:write", "desired-state:read", "inventory:read"]

    with SessionLocal() as db:
        stored = db.query(MachineToken).filter(MachineToken.name == "auditor-dc1").one()
        assert stored.token_hash != raw
        assert raw not in stored.token_hash
        assert stored.token_prefix == raw[:12]

    listed = client.get("/api/v1/machine-tokens", headers=auth(admin_token))
    assert listed.status_code == 200
    body = json.dumps(listed.json())
    assert raw not in body
    assert stored.token_hash not in body
    assert "token_hash" not in body


def test_token_scope_enforcement(client: TestClient, admin_token: str) -> None:
    device = make_device(client, admin_token)
    auditor, auditor_raw = issue(client, admin_token)
    provisioner, provisioner_raw = issue(
        client, admin_token, name="provisioner-dc1", subject="provisioner@london-dc1", kind="provisioner"
    )

    # auditor can read inventory and desired state
    inventory = client.get("/api/v1/internal/inventory/devices", headers={"X-Machine-Token": auditor_raw})
    assert inventory.status_code == 200
    assert inventory.json()[0]["hostname"] == "edge-sw01"

    desired = client.get(
        f"/api/v1/internal/desired-state/{device['id']}", headers={"X-Machine-Token": auditor_raw}
    )
    assert desired.status_code == 200

    # auditor may submit compliance data but cannot mutate inventory or issue jobs
    compliance = client.post(
        f"/api/v1/internal/devices/{device['id']}/compliance",
        json={"status": "compliant", "summary": "baseline matched"},
        headers={"X-Machine-Token": auditor_raw},
    )
    assert compliance.status_code == 200
    assert compliance.json()["compliance_status"] == "compliant"

    assert (
        client.post(
            "/api/v1/devices",
            json={"hostname": "rogue01", "platform": "cisco_ios_xe"},
            headers={"X-Machine-Token": auditor_raw},
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/api/v1/machine-tokens",
            json={"name": "escalate", "subject": "s", "kind": "worker"},
            headers={"X-Machine-Token": auditor_raw},
        ).status_code
        == 401
    )

    # a provisioner token has no compliance scope
    assert provisioner["scopes"] == ["desired-state:read", "inventory:read", "jobs:create"]
    forbidden = client.post(
        f"/api/v1/internal/devices/{device['id']}/compliance",
        json={"status": "drift"},
        headers={"X-Machine-Token": provisioner_raw},
    )
    assert forbidden.status_code == 403
    assert "compliance:write" in forbidden.json()["error"]["message"]


def test_expired_revoked_and_unknown_tokens_are_rejected(client: TestClient, admin_token: str) -> None:
    issued, raw = issue(client, admin_token)
    with SessionLocal() as db:
        stored = db.query(MachineToken).filter(MachineToken.id == issued["id"]).one()
        stored.expires_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=1)
        db.commit()

    assert (
        client.get("/api/v1/internal/inventory/devices", headers={"X-Machine-Token": raw}).status_code
        == 401
    )

    fresh, fresh_raw = issue(client, admin_token, name="auditor-fresh")
    assert (
        client.get("/api/v1/internal/inventory/devices", headers={"X-Machine-Token": fresh_raw}).status_code
        == 200
    )
    revoked = client.delete(f"/api/v1/machine-tokens/{fresh['id']}", headers=auth(admin_token))
    assert revoked.status_code == 200
    assert revoked.json()["revoked_at"] is not None
    assert (
        client.get("/api/v1/internal/inventory/devices", headers={"X-Machine-Token": fresh_raw}).status_code
        == 401
    )
    assert (
        client.get("/api/v1/internal/inventory/devices", headers={"X-Machine-Token": "nsp_not-a-token"}).status_code
        == 401
    )
    assert client.get("/api/v1/internal/inventory/devices").status_code == 401


def test_invalid_scope_request_is_rejected(client: TestClient, admin_token: str) -> None:
    response = client.post(
        "/api/v1/machine-tokens",
        json={"name": "bad-scope", "subject": "s", "kind": "worker", "scopes": ["root:everything"]},
        headers=auth(admin_token),
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_scope"


def test_scopes_cannot_exceed_the_token_kind(client: TestClient, admin_token: str) -> None:
    widened = client.post(
        "/api/v1/machine-tokens",
        json={"name": "auditor-jobs", "subject": "s", "kind": "auditor", "scopes": ["jobs:create"]},
        headers=auth(admin_token),
    )
    assert widened.status_code == 422
    assert widened.json()["error"]["code"] == "invalid_scope"

    narrowed = client.post(
        "/api/v1/machine-tokens",
        json={"name": "auditor-ro", "subject": "s", "kind": "auditor", "scopes": ["inventory:read"]},
        headers=auth(admin_token),
    )
    assert narrowed.status_code == 201, narrowed.text
    assert narrowed.json()["scopes"] == ["inventory:read"]


def test_desired_state_is_redacted_and_template_pinned(client: TestClient, admin_token: str) -> None:
    device = make_device(client, admin_token)
    _, raw = issue(client, admin_token)

    response = client.get(
        f"/api/v1/internal/desired-state/{device['id']}", headers={"X-Machine-Token": raw}
    )
    assert response.status_code == 200
    body = response.json()
    assert body["template"] == {
        "release": "v2.1.0",
        "path": "templates/cisco_iosxe/access.j2",
        "pinned": True,
    }
    assert body["device"]["hostname"] == "edge-sw01"
    assert body["device"]["site"]["code"] == "LON-HQ"

    serialized = json.dumps(body)
    assert "credential_ref" not in serialized
    assert "vault:" not in serialized
    assert "password" not in serialized.lower()

    assert (
        client.get("/api/v1/internal/desired-state/9999", headers={"X-Machine-Token": raw}).status_code
        == 404
    )
