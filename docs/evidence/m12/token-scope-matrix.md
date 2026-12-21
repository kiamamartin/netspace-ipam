# M12 machine-token scope matrix (M12-AC-006)

Generated from `KIND_SCOPES` and exercised live against the API (status codes observed).

## Default (maximum) scopes per kind

| kind | scopes |
| --- | --- |
| `auditor` | `inventory:read`, `desired-state:read`, `compliance:write` |
| `provisioner` | `inventory:read`, `desired-state:read`, `jobs:create` |
| `worker` | `inventory:read`, `desired-state:read`, `compliance:write`, `jobs:create` |

Explicit scopes may narrow a kind's set, never widen it (`invalid_scope`, 422).

## Observed responses with each kind's token (`X-Machine-Token`)

| endpoint | auditor | provisioner | worker |
| --- | --- | --- | --- |
| GET /internal/inventory/devices | 200 | 200 | 200 |
| GET /internal/desired-state/{id} | 200 | 200 | 200 |
| POST /internal/devices/{id}/compliance | 200 | 403 | 200 |
| POST /sites (inventory write) | 401 | 401 | 401 |
| POST /machine-tokens (issue) | 401 | 401 | 401 |

`jobs:create` is granted but has no endpoint until M13.
Inventory writes and token issuance do not accept machine tokens (401: user bearer auth only).
