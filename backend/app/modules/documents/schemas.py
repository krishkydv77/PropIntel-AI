"""Pydantic schemas that validate the *set* of fields extracted from a document (types, ranges, cross-field rules)."""
from datetime import date
from decimal import Decimal

from pydantic import BaseModel, Field, ValidationError, model_validator


class _Base(BaseModel):
    model_config = {"extra": "ignore"}


class LeaseExtraction(_Base):
    property_address: str | None = Field(default=None, min_length=5)
    monthly_rent: Decimal | None = Field(default=None, gt=0, lt=1_000_000_000)
    area_sqft: float | None = Field(default=None, ge=20, le=5_000_000)
    lease_start: date | None = None
    lease_end: date | None = None
    owner: str | None = Field(default=None, min_length=2)
    tenant: str | None = Field(default=None, min_length=2)
    security_deposit: Decimal | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def dates_in_order(self):
        if self.lease_start and self.lease_end and self.lease_end <= self.lease_start:
            raise ValueError("lease_end must be after lease_start")
        return self


class InvoiceExtraction(_Base):
    invoice_number: str | None = Field(default=None, min_length=1)
    invoice_date: date | None = None
    amount: Decimal | None = Field(default=None, gt=0)
    property_address: str | None = None


class MaintenanceExtraction(_Base):
    work_order: str | None = Field(default=None, min_length=1)
    cost: Decimal | None = Field(default=None, ge=0)
    property_address: str | None = None


class OwnershipExtraction(_Base):
    owner: str | None = Field(default=None, min_length=2)
    survey_number: str | None = None
    property_address: str | None = None


SCHEMAS = {"lease": LeaseExtraction, "invoice": InvoiceExtraction, "maintenance": MaintenanceExtraction, "ownership": OwnershipExtraction}


def validate_set(doc_type: str, values: dict) -> dict[str, str]:
    """Returns {field: message} for every field that violates the schema ('__root__' for cross-field errors)."""
    model = SCHEMAS.get(doc_type)
    if not model:
        return {}
    try:
        model(**values)
    except ValidationError as e:
        return {(str(err["loc"][0]) if err["loc"] else "__root__"): err["msg"].replace("Value error, ", "") for err in e.errors()}
    return {}
