from fastapi import APIRouter

api_router = APIRouter(prefix="/api/v1")


def _include():
    from app.modules.auth.router import router as auth
    from app.modules.organizations.router import router as org
    from app.modules.users.router import router as users
    from app.modules.system import router as system
    for r in (auth, org, users, system):
        api_router.include_router(r)
    for modname in ("ingestion", "connectors", "properties", "intelligence", "documents", "rag", "agents", "mcp",
                    "governance", "analytics", "billing"):
        try:
            mod = __import__(f"app.modules.{modname}.router", fromlist=["router"])
        except ModuleNotFoundError as e:  # module not written yet / optional
            if f"app.modules.{modname}" not in str(e):
                raise
            continue
        api_router.include_router(mod.router)


_include()
