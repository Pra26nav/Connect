from typing import Annotated

from beanie import Document, Indexed
from pydantic import BaseModel, field_validator

from tenant_core.exceptions import TenantIsolationError


def _validate_workspace_id(value: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise TenantIsolationError("workspace_id must be a non-empty string")
    return value.strip()


class TenantBaseModel(BaseModel):
    """Pydantic base model requiring a non-empty workspace_id."""

    workspace_id: str

    @field_validator("workspace_id")
    @classmethod
    def validate_workspace_id(cls, value: str) -> str:
        return _validate_workspace_id(value)


class TenantDocument(Document):
    """Beanie/Pydantic base document requiring an indexed non-empty workspace_id."""

    workspace_id: Annotated[str, Indexed()]

    @field_validator("workspace_id")
    @classmethod
    def validate_workspace_id(cls, value: str) -> str:
        return _validate_workspace_id(value)
