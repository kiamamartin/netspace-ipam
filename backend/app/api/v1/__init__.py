"""Version 1 API routes."""

from fastapi import APIRouter, Depends

from app.api.deps import require_viewer
from app.api.v1 import (
    allocation_plans,
    auth,
    calculator,
    dashboard,
    departments,
    devices,
    interfaces,
    internal,
    ip_addresses,
    machine_tokens,
    neon_auth,
    networks,
    reports,
    sites,
    subnets,
    vlans,
)

api_router = APIRouter()
#: inventory, planning, reporting and audit data is never readable anonymously;
#: health, sign-in and the stateless calculator stay public, and the internal
#: routes authenticate machine tokens instead.
signed_in = [Depends(require_viewer)]
api_router.include_router(auth.router, prefix="/auth", tags=["auth"])
api_router.include_router(neon_auth.router, prefix="/auth/neon", tags=["auth"])
api_router.include_router(calculator.router, prefix="/calculator", tags=["calculator"])
api_router.include_router(networks.router, prefix="/networks", tags=["networks"], dependencies=signed_in)
api_router.include_router(subnets.router, prefix="/subnets", tags=["subnets"], dependencies=signed_in)
api_router.include_router(ip_addresses.router, prefix="/ip-addresses", tags=["ip-addresses"], dependencies=signed_in)
api_router.include_router(departments.router, prefix="/departments", tags=["departments"], dependencies=signed_in)
api_router.include_router(allocation_plans.router, prefix="/allocation-plans", tags=["allocation-plans"], dependencies=signed_in)
api_router.include_router(reports.router, prefix="/reports", tags=["reports"], dependencies=signed_in)
api_router.include_router(dashboard.router, prefix="", tags=["dashboard"], dependencies=signed_in)

# --- M12 automation inventory and identity ---------------------------------
api_router.include_router(sites.router, prefix="/sites", tags=["sites"], dependencies=signed_in)
api_router.include_router(vlans.router, prefix="/vlans", tags=["vlans"], dependencies=signed_in)
api_router.include_router(devices.router, prefix="/devices", tags=["devices"], dependencies=signed_in)
api_router.include_router(interfaces.router, prefix="/interfaces", tags=["interfaces"], dependencies=signed_in)
api_router.include_router(machine_tokens.router, prefix="/machine-tokens", tags=["machine-tokens"], dependencies=signed_in)
api_router.include_router(internal.router, prefix="/internal", tags=["internal"])

__all__ = ["api_router", "auth"]
