"""Creates a demo organization with one user per role and loads the sample data (idempotent).

    python scripts/seed_demo.py            # demo org + users + sample CSV + sample lease PDFs
Demo password for every user: Demo-Passw0rd!   (DEVELOPMENT ONLY — never run against production)"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select  # noqa: E402

from app.core.config import settings  # noqa: E402
from app.core.database import SessionLocal  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.models import Membership, Organization, User  # noqa: E402
from app.modules.billing import service as billing  # noqa: E402

PASSWORD = "Demo-Passw0rd!"
USERS = [("admin@demo.example.com", "Demo Admin", "org_admin"), ("superadmin@demo.example.com", "Sam Super-Admin", "super_admin"), ("dataadmin@demo.example.com", "Dana Data-Admin", "data_admin"),
         ("analyst@demo.example.com", "Ana Analyst", "analyst"), ("reviewer@demo.example.com", "Ravi Reviewer", "reviewer"),
         ("viewer@demo.example.com", "Vik Viewer", "viewer")]
SAMPLE = Path(__file__).resolve().parents[2] / "data" / "sample"


def main():
    if settings.is_production:
        sys.exit("refusing to seed demo data in production")
    db = SessionLocal()
    try:
        billing.ensure_plans(db)
        org = db.execute(select(Organization).where(Organization.slug == "demo-realty")).scalar_one_or_none()
        if not org:
            org = Organization(name="Demo Realty Pvt Ltd", slug="demo-realty", settings={})
            db.add(org)
            db.flush()
            billing.start_trial(db, org.id)
        for email, name, role in USERS:
            u = db.execute(select(User).where(User.email == email)).scalar_one_or_none()
            if not u:
                u = User(email=email, full_name=name, password_hash=hash_password(PASSWORD), email_verified=True)
                db.add(u)
                db.flush()
            if not db.query(Membership).filter_by(org_id=org.id, user_id=u.id).first():
                db.add(Membership(org_id=org.id, user_id=u.id, role=role))
        db.commit()
        admin = db.execute(select(User).where(User.email == USERS[0][0])).scalar_one()
        from app.modules.ingestion import service as ing
        from app.modules.documents import service as docs
        from app.models import ImportJob, Document
        from app.workers import jobs
        import app.workers.registry  # noqa: F401
        csv_path = SAMPLE / "property_sources.csv"
        if csv_path.exists() and not db.query(ImportJob).filter_by(org_id=org.id).count():
            job = ing.create_job_from_upload(db, org.id, admin.id, csv_path.name, csv_path.read_bytes())
            cols, _ = ing.read_rows(job.file_path, job.file_kind, 1)
            job.mapping, job.source_id, job.status = ing.suggest_mapping(cols), ing.get_default_source(db, org.id, job.file_kind).id, "queued"
            db.commit()
            ing.run_import(job.id)
            print("imported sample CSV")
        if not db.query(Document).filter_by(org_id=org.id).count():
            for f in [SAMPLE / "lease_lake_view.pdf", SAMPLE / "lease_main_street.pdf"]:
                d, _ = docs.create_document(db, org, admin.id, f.name, f.read_bytes(), None, None)
                db.commit()
                print("uploaded", f.name, "->", d.doc_type)
        print(f"\nDemo ready. Sign in at http://localhost:8000 with any of:\n" + "\n".join(f"  {e}  ({r})" for e, _, r in USERS) + f"\nPassword: {PASSWORD}")
    finally:
        db.close()


if __name__ == "__main__":
    main()
