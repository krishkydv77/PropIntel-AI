import contextvars
import uuid

request_id_var = contextvars.ContextVar("request_id", default="-")
correlation_id_var = contextvars.ContextVar("correlation_id", default="-")
org_id_var = contextvars.ContextVar("org_id", default="-")
user_id_var = contextvars.ContextVar("user_id", default="-")


def new_id() -> str:
    return uuid.uuid4().hex


def set_context(request_id=None, correlation_id=None, org_id=None, user_id=None):
    if request_id is not None:
        request_id_var.set(request_id)
    if correlation_id is not None:
        correlation_id_var.set(correlation_id)
    if org_id is not None:
        org_id_var.set(org_id)
    if user_id is not None:
        user_id_var.set(user_id)


def snapshot() -> dict:
    return {"request_id": request_id_var.get(), "correlation_id": correlation_id_var.get(),
            "org_id": org_id_var.get(), "user_id": user_id_var.get()}
