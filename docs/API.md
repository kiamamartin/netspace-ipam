# NetSpace IPAM — API reference

Base prefix: `/api/v1` · Interactive docs: `/docs` (Swagger) ·
Errors: `{"error": {"code", "message", "details": [{"field", "message"}]}}`

> This file documents the **implemented v1 API**. Target automation endpoints
> are specified in [ARCHITECTURE.md](ARCHITECTURE.md) Part II and are added here
> as each milestone lands. Do not treat the Part II surface as available.

## Health

| Method | Path | Description |
| --- | --- | --- |
| GET | `/health` | Liveness + algorithm version |

## Calculator (stateless)

| Method | Path | Description |
| --- | --- | --- |
| POST | `/calculator/subnet` | Subnet properties for a CIDR/address/prefix; optional `hosts` / `prefix_length` |
| POST | `/calculator/vlsm` | Run a VLSM allocation (preview only, nothing stored) |
| POST | `/calculator/split` | Split a network into `count` equal subnets or a target prefix |
| POST | `/calculator/summarize` | Summarize a list of networks into aggregates |
| POST | `/calculator/validate` | Validate CIDR / VLAN / gateway / full department set without allocating |

## Inventory

Reads require sign-in. Every route under inventory, allocation plans,
reports, dashboard/audit, sites, VLANs, devices, interfaces and machine tokens
needs a bearer token from any role (`viewer` and up); an anonymous request
receives `401`. Only `/health`, `/auth/*` and the stateless calculator are
public. Writes still require `operator`/`admin` as listed.

| Method | Path | Description |
| --- | --- | --- |
| GET/POST | `/networks` | List (`q`, `family`, `environment`, `status`, `sort`, paging) / create |
| GET/PATCH/DELETE | `/networks/{id}` | Detail (with computed properties + subnets) / update / delete (409 if not empty) |
| GET/POST | `/subnets` | List (`q`, `network_id`, `status`, `owner`, `site`, paging; rows include `ip_address_count` + `utilization`) / allocate (422 misaligned, 409 overlap/duplicate) |
| GET/PATCH/DELETE | `/subnets/{id}` | Detail (includes utilization) / update (move, owner, location, state; revalidate) / delete |
| POST | `/subnets/{id}/reserve` | Reserve a subnet (409 invalid lifecycle transition) |
| POST | `/subnets/{id}/release` | Release a subnet; `?force=true` when addresses still exist (409 `subnet_not_empty`) |
| GET | `/subnets/{id}/history` | Audit/event history for the subnet (newest first) |
| GET/POST | `/ip-addresses` | List (`q`, `status`, `subnet_id`, `department_id`, paging) / register address |
| GET/PATCH/DELETE | `/ip-addresses/{id}` | Detail / update / delete |
| POST | `/ip-addresses/{id}/reserve` | Reserve an available address (409 invalid lifecycle transition) |
| POST | `/ip-addresses/{id}/release` | Release a reserved address (row removed, history retained) |
| GET | `/ip-addresses/{id}/history` | Audit/event history for the address (newest first) |
| GET/POST | `/departments` | List / create |
| GET/PATCH/DELETE | `/departments/{id}` | Detail / update / delete |

## Authentication and user administration

| Method | Path | Description |
| --- | --- | --- |
| POST | `/auth/login` | Exchange username/password for a bearer token (rate limited) |
| GET | `/auth/me` | Current authenticated identity |
| GET | `/auth/neon/me` | Neon Auth identity: verifies an `Authorization: Bearer <jwt>` issued by Managed Better Auth against `NEON_AUTH_JWKS_URL` (additive second identity path; v1 auth unchanged) |
| POST | `/auth/neon/session` | Exchange a verified Neon JWT for an app bearer session (same `TokenOut` shape as `/auth/login`). Provisions the local user on first use: role `NETSPACE_NEON_DEFAULT_ROLE` (default `viewer`), or `admin` when the email is listed in `NETSPACE_NEON_ADMIN_EMAILS`. Disabled accounts → `403 account_disabled`. Rate limited (10/60 s per IP) |
| GET/POST | `/auth/users` | List / create users (admin only) |
| PATCH/DELETE | `/auth/users/{id}` | Update role/password/active flag / delete (admin only) |

## Allocation plans

| Method | Path | Description |
| --- | --- | --- |
| GET/POST | `/allocation-plans` | List / save a plan (validated, nothing committed) |
| GET/PATCH | `/allocation-plans/{id}` | Full plan (inputs + results) / notes & name |
| POST | `/allocation-plans/{id}/activate` | Transactionally commit the plan to inventory |
| POST | `/allocation-plans/{id}/recalculate` | Recompute from stored inputs |
| POST | `/allocation-plans/{id}/archive` | Archive an eligible plan |

## Reports

Export endpoints require authentication (`Authorization: Bearer ...`); an
anonymous request receives `401` before the resource is resolved (no
enumeration).

| Method | Path | Description |
| --- | --- | --- |
| GET | `/reports/networks/{id}/csv` \| `xlsx` \| `pdf` | Network report export |
| GET | `/reports/allocation-plans/{id}/csv` \| `xlsx` \| `pdf` | Plan export |

## Dashboard & audit

| Method | Path | Description |
| --- | --- | --- |
| GET | `/dashboard/summary` | Counts, utilization, conflicts, near-capacity, recent activity (authenticated roles) |
| GET | `/audit-events` | Paginated audit log (`resource_type`, `action` filters) |

## Automation inventory and identity (M12)

Operator/admin writes use the normal bearer token. The internal routes accept
only machine tokens (`X-Machine-Token`); user tokens are rejected there.

| Method | Path | Description |
| --- | --- | --- |
| GET/POST | `/sites` | List (`q`, `status`, paging) / create a site (`code` is a stable upper-case identifier) |
| GET/PATCH/DELETE | `/sites/{id}` | Detail / update / delete (409 `site_in_use` while networks, departments, VLANs or devices reference it) |
| GET/POST | `/vlans` | List (`site_id`, `vlan_id`, `status`, `q`) / create; `(site_id, vlan_id)` is unique per site |
| GET/PATCH/DELETE | `/vlans/{id}` | Detail / update / delete (409 `vlan_in_use` while subnets or interfaces reference it) |
| GET/POST | `/devices` | List (`site_id`, `platform`, `compliance_status`, `config_managed`, `q`) / create (canonical lower-case unique hostname, unique management IP) |
| GET/PATCH/DELETE | `/devices/{id}` | Detail / update / delete (409 `device_in_use` while addresses are assigned) |
| GET/POST | `/devices/{id}/interfaces` | List / create an interface; a VLAN from another site → 422 `vlan_site_mismatch` |
| GET/PATCH/DELETE | `/interfaces/{id}` | Detail / update / delete (409 `interface_in_use` while addresses are assigned) |
| POST | `/interfaces/{id}/assignments` | Assign a tracked address to an interface (`ip_address_id`); dual-writes `ip_addresses.device` |
| DELETE | `/interfaces/{id}/assignments/{assignment_id}` | Unassign an address (blocked address/interface deletion becomes possible afterwards) |
| GET/POST | `/machine-tokens` | List (prefix + scopes only) / issue a scoped token (admin). Plaintext is returned **once** |
| DELETE | `/machine-tokens/{id}` | Revoke a machine token (admin) |
| GET | `/internal/inventory/devices` | Redacted device inventory (scope `inventory:read`) |
| GET | `/internal/desired-state/{device_id}` | Intent + pinned template binding; never credentials or rendered config (scope `desired-state:read`) |
| POST | `/internal/devices/{id}/compliance` | Submit `compliant`/`drift`/`error` (scope `compliance:write`) |

Machine-token scopes: `inventory:read`, `desired-state:read`,
`compliance:write`, `jobs:create`. An auditor token carries the first three and
cannot mutate inventory or create jobs. Explicit `scopes` on issue may narrow a
kind's set but never widen it (`invalid_scope`). Device rows store only
`credential_ref`; no secret column exists.

## Correlation IDs

Every response carries `X-Request-ID`. A well-formed inbound value (1–64 of
`A-Z a-z 0-9 . _ : -`) is reused; anything else is replaced with a generated
ID. Audit events record it as `correlation_id`.

## Status codes

- `200/201` success · `401` unauthenticated · `403` forbidden role/scope · `404`
  not found · `409` conflicts (overlap, duplicate name, plan conflicts, network
  not empty, invalid lifecycle transition, `duplicate_vlan`, `duplicate_hostname`,
  `duplicate_management_ip`, `site_in_use`, `vlan_in_use`, `device_in_use`,
  `interface_in_use`, `ip_already_assigned`) · `422` validation (host bits set,
  misaligned, family mismatch, VLSM requirement errors, `invalid_platform`,
  `vlan_site_mismatch`, `site_mismatch`, `managed_device_requires_site`,
  `invalid_credential_ref`, `invalid_scope`) · `429` login rate limit · `413`
  request body too large · `500` never exposes internals.
