"""M12 inventory model tests: sites, VLANs, devices, interfaces, assignments.

API-level tests exercise the real service layer and audit trail. Unit-level
constraint evidence on SQLite; PostgreSQL evidence is produced separately by the
M12 gate drill (see docs/evidence/m12).
"""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import inspect

from app.db.session import SessionLocal
from app.models import Device
from app.models.audit import AuditEvent


def auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def make_site(client: TestClient, token: str, code: str = "LON-HQ", name: str = "London HQ") -> dict:
    response = client.post(
        "/api/v1/sites", json={"code": code, "name": name, "timezone": "Europe/London"}, headers=auth(token)
    )
    assert response.status_code == 201, response.text
    return response.json()


def make_network(client: TestClient, token: str, site_id: int, cidr: str = "10.10.0.0/16") -> dict:
    response = client.post(
        "/api/v1/networks",
        json={"name": f"Net {cidr}", "cidr": cidr, "site_id": site_id},
        headers=auth(token),
    )
    assert response.status_code == 201, response.text
    return response.json()


def make_subnet(
    client: TestClient, token: str, network_id: int, cidr: str = "10.10.0.0/24", vlan_id: int = 10
) -> dict:
    response = client.post(
        "/api/v1/subnets",
        json={"network_id": network_id, "name": f"Subnet {cidr}", "cidr": cidr, "vlan_id": vlan_id},
        headers=auth(token),
    )
    assert response.status_code == 201, response.text
    return response.json()


def make_device(client: TestClient, token: str, **overrides) -> dict:
    payload = {
        "hostname": "access-sw01",
        "platform": "cisco_ios_xe",
        "site_id": None,
        "config_managed": False,
    }
    payload.update(overrides)
    response = client.post("/api/v1/devices", json=payload, headers=auth(token))
    return response.json() | {"_status": response.status_code}


# ---------------------------------------------------------------------------
# Sites
# ---------------------------------------------------------------------------


def test_site_crud_delete_blocked_while_referenced(client: TestClient, admin_token: str) -> None:
    site = make_site(client, admin_token)
    assert site["code"] == "LON-HQ"

    listed = client.get("/api/v1/sites", params={"q": "London"}, headers=auth(admin_token)).json()
    assert listed["total"] == 1

    updated = client.patch(
        f"/api/v1/sites/{site['id']}",
        json={"timezone": "Europe/London", "status": "active"},
        headers=auth(admin_token),
    )
    assert updated.status_code == 200

    network = make_network(client, admin_token, site["id"])
    assert network["site_id"] == site["id"]
    assert network["site"] == "London HQ"  # legacy text mirrored from the registry

    blocked = client.delete(f"/api/v1/sites/{site['id']}", headers=auth(admin_token))
    assert blocked.status_code == 409
    assert blocked.json()["error"]["code"] == "site_in_use"

    spare = make_site(client, admin_token, code="LEEDS", name="Leeds")
    assert client.delete(f"/api/v1/sites/{spare['id']}", headers=auth(admin_token)).status_code == 204


def test_site_codes_are_unique_and_anonymous_writes_rejected(client: TestClient, admin_token: str) -> None:
    make_site(client, admin_token)
    duplicate = client.post(
        "/api/v1/sites", json={"code": "LON-HQ", "name": "Other"}, headers=auth(admin_token)
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "duplicate_code"
    assert client.post("/api/v1/sites", json={"code": "X1", "name": "Y"}).status_code == 401


# ---------------------------------------------------------------------------
# VLAN registry and dual-write
# ---------------------------------------------------------------------------


def test_vlans_unique_per_site_and_delete_blocked(client: TestClient, admin_token: str) -> None:
    london = make_site(client, admin_token)
    leeds = make_site(client, admin_token, code="LEEDS", name="Leeds")

    first = client.post(
        "/api/v1/vlans", json={"site_id": london["id"], "vlan_id": 10, "name": "Users"}, headers=auth(admin_token)
    )
    assert first.status_code == 201
    second = client.post(
        "/api/v1/vlans", json={"site_id": leeds["id"], "vlan_id": 10, "name": "Users"}, headers=auth(admin_token)
    )
    assert second.status_code == 201  # same number, different site is legal

    conflict = client.post(
        "/api/v1/vlans", json={"site_id": london["id"], "vlan_id": 10, "name": "Duplicate"}, headers=auth(admin_token)
    )
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "duplicate_vlan"

    network = make_network(client, admin_token, london["id"])
    subnet = make_subnet(client, admin_token, network["id"])
    assert subnet["vlan_ref_id"] == first.json()["id"]

    in_use = client.delete(f"/api/v1/vlans/{first.json()['id']}", headers=auth(admin_token))
    assert in_use.status_code == 409
    assert in_use.json()["error"]["code"] == "vlan_in_use"
    assert client.delete(f"/api/v1/vlans/{second.json()['id']}", headers=auth(admin_token)).status_code == 204


def test_subnet_vlan_change_dual_writes_registry(client: TestClient, admin_token: str) -> None:
    site = make_site(client, admin_token)
    network = make_network(client, admin_token, site["id"])
    subnet = make_subnet(client, admin_token, network["id"], vlan_id=42)

    vlans = client.get("/api/v1/vlans", params={"site_id": site["id"]}, headers=auth(admin_token)).json()["items"]
    assert [(v["vlan_id"], v["name"]) for v in vlans] == [(42, subnet["name"])]

    moved = client.patch(
        f"/api/v1/subnets/{subnet['id']}", json={"vlan_id": 43}, headers=auth(admin_token)
    )
    assert moved.status_code == 200
    registry = client.get("/api/v1/vlans", params={"site_id": site["id"]}, headers=auth(admin_token)).json()["items"]
    numbers = sorted(v["vlan_id"] for v in registry)
    assert numbers == [42, 43]
    ref = next(v for v in registry if v["vlan_id"] == 43)
    assert moved.json()["vlan_ref_id"] == ref["id"]


# ---------------------------------------------------------------------------
# Devices
# ---------------------------------------------------------------------------


def test_device_identity_and_inventory_first_rules(client: TestClient, admin_token: str) -> None:
    inventory_only = make_device(client, admin_token, hostname="CORE-SW01")
    assert inventory_only["_status"] == 201
    assert inventory_only["hostname"] == "core-sw01"
    assert inventory_only["compliance_status"] == "disabled"

    duplicate = make_device(client, admin_token, hostname="Core-SW01")
    assert duplicate["_status"] == 409
    assert duplicate["error"]["code"] == "duplicate_hostname"

    missing_site = make_device(
        client, admin_token, hostname="edge-fw01", config_managed=True, credential_ref="vault:netops/fw"
    )
    assert missing_site["_status"] == 422
    assert missing_site["error"]["code"] == "managed_device_requires_site"

    site = make_site(client, admin_token)
    managed = make_device(
        client,
        admin_token,
        hostname="edge-fw01",
        site_id=site["id"],
        config_managed=True,
        audit_enabled=True,
        credential_ref="vault:netops/fw01",
        management_ip="10.10.0.254",
        template_release="v2.1.0",
    )
    assert managed["_status"] == 201
    assert managed["compliance_status"] == "unknown"
    assert managed["site_code"] == "LON-HQ"

    second_ip = make_device(
        client, admin_token, hostname="edge-fw02", management_ip="10.10.0.254"
    )
    assert second_ip["_status"] == 409
    assert second_ip["error"]["code"] == "duplicate_management_ip"

    bad_platform = make_device(client, admin_token, hostname="odd01", platform="commodore64")
    assert bad_platform["_status"] == 422
    assert bad_platform["error"]["code"] == "invalid_platform"

    bad_ref = make_device(client, admin_token, hostname="odd02", credential_ref="user:pass word")
    assert bad_ref["_status"] == 422
    assert bad_ref["error"]["code"] == "invalid_credential_ref"


def test_device_rows_hold_only_a_credential_reference() -> None:
    columns = {column.name for column in inspect(Device).columns}
    assert "credential_ref" in columns
    forbidden = {"password", "secret", "community", "private_key", "api_key", "token", "webhook_secret"}
    assert not (columns & forbidden)


# ---------------------------------------------------------------------------
# Interfaces and assignments
# ---------------------------------------------------------------------------


def test_interfaces_and_assignment_lifecycle(client: TestClient, admin_token: str) -> None:
    london = make_site(client, admin_token)
    leeds = make_site(client, admin_token, code="LEEDS", name="Leeds")
    london_vlan = client.post(
        "/api/v1/vlans", json={"site_id": london["id"], "vlan_id": 10, "name": "Users"}, headers=auth(admin_token)
    ).json()
    leeds_vlan = client.post(
        "/api/v1/vlans", json={"site_id": leeds["id"], "vlan_id": 10, "name": "Users"}, headers=auth(admin_token)
    ).json()

    device = make_device(
        client, admin_token, hostname="access-sw01", site_id=london["id"], management_ip="10.10.0.2"
    )
    other_device = make_device(
        client, admin_token, hostname="access-sw02", site_id=leeds["id"], management_ip="10.32.0.2"
    )

    mismatch = client.post(
        f"/api/v1/devices/{device['id']}/interfaces",
        json={"name": "Gi1/0/1", "access_vlan_ref_id": leeds_vlan["id"]},
        headers=auth(admin_token),
    )
    assert mismatch.status_code == 422
    assert mismatch.json()["error"]["code"] == "vlan_site_mismatch"

    interface = client.post(
        f"/api/v1/devices/{device['id']}/interfaces",
        json={"name": "Gi1/0/1", "mode": "access", "access_vlan_ref_id": london_vlan["id"]},
        headers=auth(admin_token),
    )
    assert interface.status_code == 201
    interface_id = interface.json()["id"]

    duplicate_interface = client.post(
        f"/api/v1/devices/{device['id']}/interfaces",
        json={"name": "Gi1/0/1"},
        headers=auth(admin_token),
    )
    assert duplicate_interface.status_code == 409
    assert duplicate_interface.json()["error"]["code"] == "duplicate_interface"

    network = make_network(client, admin_token, london["id"])
    subnet = make_subnet(client, admin_token, network["id"], cidr="10.10.0.0/24", vlan_id=10)
    ip = client.post(
        "/api/v1/ip-addresses",
        json={"subnet_id": subnet["id"], "address": "10.10.0.50", "hostname": "ws-01", "status": "assigned"},
        headers=auth(admin_token),
    )
    assert ip.status_code == 201
    ip_id = ip.json()["id"]

    assigned = client.post(
        f"/api/v1/interfaces/{interface_id}/assignments",
        json={"ip_address_id": ip_id},
        headers=auth(admin_token),
    )
    assert assigned.status_code == 201
    assert assigned.json()["device_hostname"] == "access-sw01"

    # legacy ip_addresses.device is dual-written
    tracked = client.get(f"/api/v1/ip-addresses/{ip_id}", headers=auth(admin_token)).json()
    assert tracked["device"] == "access-sw01"

    duplicate = client.post(
        f"/api/v1/interfaces/{interface_id}/assignments",
        json={"ip_address_id": ip_id},
        headers=auth(admin_token),
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "duplicate_assignment"

    assert client.delete(f"/api/v1/interfaces/{interface_id}", headers=auth(admin_token)).status_code == 409
    assert client.delete(f"/api/v1/ip-addresses/{ip_id}", headers=auth(admin_token)).status_code == 409
    assert client.delete(f"/api/v1/devices/{device['id']}", headers=auth(admin_token)).status_code == 409

    unassigned = client.delete(
        f"/api/v1/interfaces/{interface_id}/assignments/{assigned.json()['id']}",
        headers=auth(admin_token),
    )
    assert unassigned.status_code == 204
    assert client.get(f"/api/v1/ip-addresses/{ip_id}", headers=auth(admin_token)).json()["device"] is None

    # an address from another site cannot be assigned to this device
    leeds_network = make_network(client, admin_token, leeds["id"], cidr="10.32.0.0/16")
    leeds_subnet = make_subnet(client, admin_token, leeds_network["id"], cidr="10.32.0.0/24")
    client.post(
        "/api/v1/ip-addresses",
        json={"subnet_id": leeds_subnet["id"], "address": "10.32.0.77", "status": "assigned"},
        headers=auth(admin_token),
    )
    leeds_interface = client.post(
        f"/api/v1/devices/{other_device['id']}/interfaces",
        json={"name": "Gi1/0/1", "access_vlan_ref_id": leeds_vlan["id"]},
        headers=auth(admin_token),
    )
    assert leeds_interface.status_code == 201
    cross_site = client.post(
        f"/api/v1/interfaces/{leeds_interface.json()['id']}/assignments",
        json={"ip_address_id": ip_id},
        headers=auth(admin_token),
    )
    assert cross_site.status_code == 422
    assert cross_site.json()["error"]["code"] == "site_mismatch"

    assert client.delete(f"/api/v1/interfaces/{interface_id}", headers=auth(admin_token)).status_code == 204


# ---------------------------------------------------------------------------
# Audit trail and desired-state redaction
# ---------------------------------------------------------------------------


def test_mutations_emit_attributed_audit_events(client: TestClient, admin_token: str) -> None:
    site = make_site(client, admin_token)
    make_device(client, admin_token, hostname="audit-sw01", site_id=site["id"])

    with SessionLocal() as db:
        events = (
            db.query(AuditEvent)
            .filter(AuditEvent.resource_type.in_(["site", "device"]))
            .order_by(AuditEvent.id)
            .all()
        )
        assert {e.action for e in events} >= {"create"}
        assert all(e.actor == "adminuser" for e in events)
        assert all(e.summary for e in events)


def test_audit_events_carry_the_request_correlation_id(client: TestClient, admin_token: str) -> None:
    """M12-AC-010: an inbound X-Request-ID is echoed and recorded on the audit event."""
    response = client.post(
        "/api/v1/sites",
        json={"code": "CORR-1", "name": "Correlation Site"},
        headers={**auth(admin_token), "X-Request-ID": "change-4711"},
    )
    assert response.status_code == 201, response.text
    assert response.headers["x-request-id"] == "change-4711"

    # malformed IDs are replaced, never stored verbatim
    bad = client.post(
        "/api/v1/sites",
        json={"code": "CORR-2", "name": "Correlation Site 2"},
        headers={**auth(admin_token), "X-Request-ID": "bad id\twith spaces"},
    )
    assert bad.status_code == 201, bad.text
    generated = bad.headers["x-request-id"]
    assert generated != "bad id\twith spaces" and len(generated) == 32

    with SessionLocal() as db:
        by_resource = {
            e.resource_id: e.correlation_id
            for e in db.query(AuditEvent).filter(AuditEvent.resource_type == "site").all()
        }
    assert by_resource[str(response.json()["id"])] == "change-4711"
    assert by_resource[str(bad.json()["id"])] == generated

    events = client.get("/api/v1/audit-events", headers=auth(admin_token)).json()
    items = events["items"] if isinstance(events, dict) else events
    assert any(e.get("correlation_id") == "change-4711" for e in items)
