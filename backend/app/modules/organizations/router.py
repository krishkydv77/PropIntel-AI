from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import Principal, get_principal, require
from app.core.database import get_db
from app.models import Organization
from app.modules.governance.audit import audit
from app.modules.organizations.settings import DEFAULTS, all_settings

router = APIRouter(prefix="/org", tags=["Organization"])


class SettingsIn(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=200)
    retention_days: int | None = Field(default=None, ge=30, le=3650)
    require_approval_high_conflicts: bool | None = None
    require_approval_merges: bool | None = None
    require_approval_deletions: bool | None = None
    sla_hours: dict[str, int] | None = None
    freshness_days: int | None = Field(default=None, ge=1, le=1000)
    match_auto_threshold: float | None = Field(default=None, ge=0.5, le=1)
    match_review_threshold: float | None = Field(default=None, ge=0.3, le=1)


@router.get("")
def get_org(p: Principal = Depends(get_principal)):
    return {"id": p.org.id, "name": p.org.name, "slug": p.org.slug, "status": p.org.status, "retention_days": p.org.retention_days,
            "settings": all_settings(p.org), "created_at": p.org.created_at}


@router.patch("")
def update_org(body: SettingsIn, p: Principal = Depends(require("org:settings")), db: Session = Depends(get_db)):
    org = db.get(Organization, p.org_id)
    data = body.model_dump(exclude_none=True)
    if "name" in data:
        org.name = data.pop("name")
    if "retention_days" in data:
        org.retention_days = data.pop("retention_days")
    if "sla_hours" in data:
        bad = set(data["sla_hours"]) - set(DEFAULTS["sla_hours"])
        if bad:
            raise HTTPException(422, f"unknown SLA keys {bad}")
        data["sla_hours"] = {**DEFAULTS["sla_hours"], **(org.settings or {}).get("sla_hours", {}), **data["sla_hours"]}
    org.settings = {**(org.settings or {}), **data}
    audit(db, org.id, p.user_id, "org.settings_updated", "organization", org.id, details=body.model_dump(exclude_none=True))
    db.commit()
    return {"ok": True, "settings": all_settings(org)}
