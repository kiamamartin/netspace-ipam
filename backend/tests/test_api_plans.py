"""Integration tests for allocation plans: save, activate, recalculate, archive.

Since M5 the planning write endpoints require an authenticated operator/admin
bearer token (401 otherwise). An autouse fixture injects the shared admin token
into this module's TestClient so the endpoint tests exercise the same contract.
Anonymous/role-rejection behavior is covered by ``test_auth.py``.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


@pytest.fixture(autouse=True)
def _auth_admin_token(client: TestClient, admin_token: str) -> None:
    """Default Authorization header for every request in this module (M5 AAA)."""
    client.headers["Authorization"] = f"Bearer {admin_token}"


def _save_plan(client: TestClient, name: str = "Q1 Plan", payload: dict | None = None) -> dict:
    from app.core.config import get_settings
    from app.core.security import encode_token, password_hash, runtime_secret
    from app.db.session import SessionLocal
    from app.models.user import User

    settings = get_settings()
    with SessionLocal() as db:
        admin = db.query(User).filter(User.username == "adminuser").first()
        if admin is None:
            admin = User(
                username="adminuser",
                role="admin",
                password_hash=password_hash("AdminPass1!"),
            )
            db.add(admin)
            db.commit()
            db.refresh(admin)
        token = encode_token(
            {"uid": admin.id, "role": admin.role},
            runtime_secret(settings.auth_secret),
            expires_minutes=settings.jwt_expires_minutes,
        )
    payload = payload or {
        "base_network": "192.168.10.0/24",
        "departments": [
            {"name": "Administration", "required_hosts": 50},
            {"name": "ICT", "required_hosts": 25},
        ],
    }
    r = client.post("/api/v1/allocation-plans", json={"name": name, **payload}, headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 201, r.text
    return r.json()


def test_plan_lifecycle(client: TestClient) -> None:
    plan = _save_plan(client)
    assert plan["status"] == "draft"
    assert plan["family"] == 4
    assert len(plan["results"]["allocations"]) == 2

    # activate commits subnets to a (new) network
    r = client.post(f"/api/v1/allocation-plans/{plan['id']}/activate")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["subnets_created"] == 2
    assert body["status"] == "active"
    assert body["network_id"]

    # activating twice is a conflict
    r = client.post(f"/api/v1/allocation-plans/{plan['id']}/activate")
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "plan_active"

    # subnets now exist in inventory
    r = client.get("/api/v1/subnets", params={"network_id": body["network_id"]})
    assert r.json()["total"] == 2
    names = {i["name"] for i in r.json()["items"]}
    assert names == {"Administration", "ICT"}

    # archived plan cannot be activated
    r = client.post(f"/api/v1/allocation-plans/{plan['id']}/archive")
    assert r.status_code == 200
    assert r.json()["status"] == "archived"
    r = client.post(f"/api/v1/allocation-plans/{plan['id']}/archive")
    assert r.status_code == 409


def test_plan_activation_conflicts_with_existing_subnet(client: TestClient) -> None:
    """A plan that becomes stale (subnet created after preview) must not commit."""
    r = client.post("/api/v1/networks", json={"name": "HQ", "cidr": "192.168.10.0/24"})
    net_id = r.json()["id"]
    plan = _save_plan(client)

    # someone allocates .0/26 directly before the plan is activated
    r = client.post(
        "/api/v1/subnets",
        json={"network_id": net_id, "name": "Manual", "cidr": "192.168.10.0/26"},
    )
    assert r.status_code == 201

    r = client.post(f"/api/v1/allocation-plans/{plan['id']}/activate")
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "overlap"

    # nothing was committed: only the manual subnet exists
    r = client.get("/api/v1/subnets", params={"network_id": net_id})
    assert r.json()["total"] == 1

    # recalculate against current inputs; the engine still returns the same
    # layout (the conflict is with the DB, not the math) and the plan can be
    # archived afterwards.
    r = client.post(f"/api/v1/allocation-plans/{plan['id']}/recalculate")
    assert r.status_code == 200
    assert len(r.json()["results"]["allocations"]) == 2
    r = client.post(f"/api/v1/allocation-plans/{plan['id']}/archive")
    assert r.status_code == 200


def test_recalculate_updates_results_without_activation(client: TestClient) -> None:
    plan = _save_plan(client)
    r = client.post(f"/api/v1/allocation-plans/{plan['id']}/recalculate")
    assert r.status_code == 200
    assert r.json()["status"] == "draft"  # still a draft: nothing committed
    r = client.get("/api/v1/subnets")
    assert r.json()["total"] == 0


def test_plan_invalid_request_422(client: TestClient) -> None:
    r = client.post(
        "/api/v1/allocation-plans",
        json={
            "name": "Bad",
            "base_network": "192.168.10.0/24",
            "departments": [{"name": "A", "required_hosts": 50}, {"name": "A", "required_hosts": 10}],
        },
    )
    assert r.status_code == 422


def test_plan_insufficient_space_409(client: TestClient) -> None:
    r = client.post(
        "/api/v1/allocation-plans",
        json={
            "name": "TooBig",
            "base_network": "192.168.10.0/26",
            "departments": [{"name": "A", "required_hosts": 50}, {"name": "B", "required_hosts": 50}],
        },
    )
    assert r.status_code == 409


def test_plan_duplicate_name_409(client: TestClient) -> None:
    _save_plan(client)
    r = client.post(
        "/api/v1/allocation-plans",
        json={
            "name": "Q1 Plan",
            "base_network": "10.0.0.0/24",
            "departments": [{"name": "A", "required_hosts": 10}],
        },
    )
    assert r.status_code == 409


def test_plan_list_and_get(client: TestClient) -> None:
    _save_plan(client, name="Plan A")
    _save_plan(
        client,
        name="Plan B",
        payload={
            "base_network": "10.0.0.0/24",
            "departments": [{"name": "X", "required_hosts": 10}],
        },
    )
    r = client.get("/api/v1/allocation-plans")
    assert r.json()["total"] == 2

    r = client.get("/api/v1/allocation-plans", params={"status": "draft"})
    assert r.json()["total"] == 2

    r = client.get("/api/v1/allocation-plans", params={"q": "Plan B"})
    assert r.json()["total"] == 1
    plan_id = r.json()["items"][0]["id"]
    assert client.get(f"/api/v1/allocation-plans/{plan_id}").status_code == 200
    assert client.get("/api/v1/allocation-plans/9999").status_code == 404


def test_plan_activation_creates_network_when_missing(client: TestClient) -> None:
    plan = _save_plan(client)
    r = client.post(f"/api/v1/allocation-plans/{plan['id']}/activate")
    assert r.status_code == 200
    network_id = r.json()["network_id"]
    r = client.get(f"/api/v1/networks/{network_id}")
    assert r.status_code == 200
    assert r.json()["cidr"] == "192.168.10.0/24"
    assert len(r.json()["subnets"]) == 2


def test_update_plan_metadata(client: TestClient) -> None:
    plan = _save_plan(client)
    r = client.patch(f"/api/v1/allocation-plans/{plan['id']}", json={"notes": "Reviewed by NOC"})
    assert r.status_code == 200
    assert r.json()["notes"] == "Reviewed by NOC"


def test_plan_activation_conflicts_with_reserved_subnet(client: TestClient) -> None:
    """Reserved space is held: plan activation must treat it as occupied, like create_subnet."""
    net_id = client.post("/api/v1/networks", json={"name": "HQ", "cidr": "192.168.10.0/24"}).json()["id"]
    plan = _save_plan(client)
    r = client.post(
        "/api/v1/subnets",
        json={"network_id": net_id, "name": "Held", "cidr": "192.168.10.0/26", "status": "reserved"},
    )
    assert r.status_code == 201, r.text

    r = client.post(f"/api/v1/allocation-plans/{plan['id']}/activate")
    assert r.status_code == 409, r.text
    assert r.json()["error"]["code"] == "overlap"
    assert client.get("/api/v1/subnets", params={"network_id": net_id}).json()["total"] == 1


def test_plan_activation_reuses_released_space(client: TestClient) -> None:
    """Released space is free: activation over a released CIDR succeeds (no 500 on the unique key)."""
    net_id = client.post("/api/v1/networks", json={"name": "HQ", "cidr": "192.168.10.0/24"}).json()["id"]
    plan = _save_plan(client)
    first = plan["results"]["allocations"][0]["network"]
    sub = client.post("/api/v1/subnets", json={"network_id": net_id, "name": "Old", "cidr": first})
    assert sub.status_code == 201, sub.text
    assert client.patch(f"/api/v1/subnets/{sub.json()['id']}", json={"status": "released"}).status_code == 200

    r = client.post(f"/api/v1/allocation-plans/{plan['id']}/activate")
    assert r.status_code == 200, r.text
    rows = client.get("/api/v1/subnets", params={"network_id": net_id}).json()["items"]
    assert sorted(s["status"] for s in rows) == ["allocated", "allocated"]


def test_plan_activation_registers_subnet_vlans(client: TestClient) -> None:
    """Activated subnets dual-write their VLANs into the site registry, like manual creation."""
    site = client.post("/api/v1/sites", json={"code": "LON-HQ", "name": "London HQ", "timezone": "Europe/London"})
    assert site.status_code == 201, site.text
    site_id = site.json()["id"]
    net = client.post("/api/v1/networks", json={"name": "HQ", "cidr": "192.168.10.0/24", "site_id": site_id})
    assert net.status_code == 201, net.text
    plan = _save_plan(
        client,
        payload={
            "base_network": "192.168.10.0/24",
            "departments": [
                {"name": "Administration", "required_hosts": 50, "vlan_id": 10},
                {"name": "ICT", "required_hosts": 25, "vlan_id": 20},
            ],
        },
    )

    r = client.post(f"/api/v1/allocation-plans/{plan['id']}/activate")
    assert r.status_code == 200, r.text
    vlans = client.get("/api/v1/vlans", params={"site_id": site_id}).json()["items"]
    assert sorted(v["vlan_id"] for v in vlans) == [10, 20]
    subnets = client.get("/api/v1/subnets", params={"network_id": net.json()["id"]}).json()["items"]
    assert all(s["vlan_ref_id"] is not None for s in subnets), subnets
