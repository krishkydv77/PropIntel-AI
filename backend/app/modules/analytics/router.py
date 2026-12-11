from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.api.deps import Principal, require
from app.core.database import get_db
from app.models import Report
from app.modules.analytics import service
from app.modules.governance.audit import audit
from app.modules.intelligence import quality

router = APIRouter(tags=["Analytics & Reports"])


@router.get("/analytics/overview")
def overview(p: Principal = Depends(require("analytics:read")), db: Session = Depends(get_db)):
    return service.overview(db, p.org, p.attributes)


@router.get("/analytics/portfolio")
def portfolio(p: Principal = Depends(require("analytics:read")), db: Session = Depends(get_db)):
    return service.portfolio(db, p.org_id, p.attributes)


@router.get("/analytics/source-comparison")
def source_cmp(p: Principal = Depends(require("analytics:read")), db: Session = Depends(get_db)):
    return service.source_comparison(db, p.org_id)


@router.get("/analytics/rent-distribution")
def rent_dist(p: Principal = Depends(require("analytics:read")), db: Session = Depends(get_db)):
    return service.rent_distribution(db, p.org_id, p.attributes)


@router.get("/analytics/conflict-trends")
def trends(days: int = 30, p: Principal = Depends(require("analytics:read")), db: Session = Depends(get_db)):
    return service.conflict_trends(db, p.org_id, min(max(days, 7), 180))


@router.get("/reports")
def kinds(p: Principal = Depends(require("analytics:read"))):
    return [{"kind": k, "title": v} for k, v in service.REPORT_KINDS.items()]


@router.get("/reports/{kind}")
def preview(kind: str, p: Principal = Depends(require("analytics:read")), db: Session = Depends(get_db)):
    if kind not in service.REPORT_KINDS:
        raise HTTPException(404, "Unknown report")
    return service.build_report(db, p.org, kind, p.attributes)


@router.get("/reports/{kind}/export")
def export(kind: str, format: str = "csv", p: Principal = Depends(require("reports:export")), db: Session = Depends(get_db)):
    if kind not in service.REPORT_KINDS:
        raise HTTPException(404, "Unknown report")
    if format not in ("csv", "xlsx", "pdf"):
        raise HTTPException(422, "format must be csv, xlsx or pdf")
    rep = service.build_report(db, p.org, kind, p.attributes)
    data = {"csv": service.to_csv, "xlsx": service.to_xlsx, "pdf": service.to_pdf}[format](rep)
    db.add(Report(org_id=p.org_id, kind=kind, created_by=p.user_id, params={"format": format}, content={"summary": rep["summary"], "rows": len(rep["rows"])}))
    audit(db, p.org_id, p.user_id, "report.exported", "report", kind, details={"format": format, "rows": len(rep["rows"])})
    db.commit()
    mt = {"csv": "text/csv", "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "pdf": "application/pdf"}[format]
    return Response(data, media_type=mt, headers={"Content-Disposition": f'attachment; filename="{kind}.{format}"'})
