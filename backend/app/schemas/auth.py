from pydantic import BaseModel, EmailStr, Field, field_validator

from app.core.permissions import ROLES
from app.core.security import validate_password_strength


class _PwdMixin(BaseModel):
    @staticmethod
    def _check(v: str) -> str:
        errs = validate_password_strength(v)
        if errs:
            raise ValueError("password needs " + ", ".join(errs))
        return v


class RegisterIn(_PwdMixin):
    org_name: str = Field(min_length=2, max_length=200)
    email: EmailStr
    password: str
    full_name: str = Field(default="", max_length=200)

    @field_validator("password")
    @classmethod
    def pw(cls, v):
        return cls._check(v)


class LoginIn(BaseModel):
    email: EmailStr
    password: str = Field(max_length=256)
    org_id: str | None = None
    mfa_code: str | None = None


class RefreshIn(BaseModel):
    refresh_token: str


class SwitchOrgIn(BaseModel):
    org_id: str


class ForgotIn(BaseModel):
    email: EmailStr


class ResetIn(_PwdMixin):
    token: str
    new_password: str

    @field_validator("new_password")
    @classmethod
    def pw(cls, v):
        return cls._check(v)


class ChangePasswordIn(_PwdMixin):
    current_password: str
    new_password: str

    @field_validator("new_password")
    @classmethod
    def pw(cls, v):
        return cls._check(v)


class VerifyEmailIn(BaseModel):
    token: str


class AcceptInviteIn(_PwdMixin):
    token: str
    password: str
    full_name: str = ""

    @field_validator("password")
    @classmethod
    def pw(cls, v):
        return cls._check(v)


class ProfileIn(BaseModel):
    full_name: str | None = Field(default=None, max_length=200)
    profile: dict | None = None


class InviteIn(BaseModel):
    email: EmailStr
    role: str

    @field_validator("role")
    @classmethod
    def r(cls, v):
        if v not in ROLES:
            raise ValueError(f"role must be one of {ROLES}")
        return v


class MemberUpdateIn(BaseModel):
    role: str | None = None
    status: str | None = None
    attributes: dict | None = None

    @field_validator("role")
    @classmethod
    def r(cls, v):
        if v is not None and v not in ROLES:
            raise ValueError(f"role must be one of {ROLES}")
        return v

    @field_validator("status")
    @classmethod
    def s(cls, v):
        if v is not None and v not in ("active", "suspended"):
            raise ValueError("status must be active or suspended")
        return v


class MfaCodeIn(BaseModel):
    code: str
