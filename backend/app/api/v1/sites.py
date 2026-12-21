"""Site registry endpoints (M12-AC-001)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.orm import Session

from app.api.deps import require_operator
from app.db.session import get_db
from app.schemas.automation import SiteCreate, SiteRead, SiteUpdate
from app.services import automation_service

router = APIRouter()


@router.get("", summary="List sites")
def list_sites(
    db: Session = Depends(get_db),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    q: str | None = Query(None),
    status_filter: str | None = Query(None, alias="status"),
) -> dict:
    return automation_service.list_sites(
        db, page=page, page_size=page_size, q=q, status=status_filter
    )


@router.post("", status_code=status.HTTP_201_CREATED, response_model=SiteRead, summary="Create a site")
def create_site(
    payload: SiteCreate,
    actor: object = Depends(require_operator),
    db: Session = Depends(get_db),
) -> SiteRead:
    return automation_service.create_site(
        db, payload.model_dump(), actor=getattr(actor, "username", None)
    )


@router.get("/{site_id}", response_model=SiteRead, summary="Get a site")
def get_site(site_id: int, db: Session = Depends(get_db)) -> SiteRead:
    return automation_service.get_site(db, site_id)


@router.patch("/{site_id}", response_model=SiteRead, summary="Update a site")
def update_site(
    site_id: int,
    payload: SiteUpdate,
    actor: object = Depends(require_operator),
    db: Session = Depends(get_db),
) -> SiteRead:
    return automation_service.update_site(
        db,
        site_id,
        payload.model_dump(exclude_unset=True),
        actor=getattr(actor, "username", None),
    )


@router.delete("/{site_id}", status_code=status.HTTP_204_NO_CONTENT, summary="Delete an unreferenced site")
def delete_site(
    site_id: int,
    actor: object = Depends(require_operator),
    db: Session = Depends(get_db),
) -> Response:
    automation_service.delete_site(db, site_id, actor=getattr(actor, "username", None))
    return Response(status_code=status.HTTP_204_NO_CONTENT)
