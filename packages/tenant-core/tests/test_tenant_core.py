from unittest.mock import AsyncMock, MagicMock

import pytest
from beanie import PydanticObjectId
from pydantic import ValidationError
from tenant_core import (
    TenantBaseModel,
    TenantDocument,
    TenantIsolationError,
    TenantScopedRepository,
)


class SampleItem(TenantDocument):
    name: str


def test_tenant_base_model_requires_non_empty_workspace_id() -> None:
    model = TenantBaseModel(workspace_id="  ws-1  ")
    assert model.workspace_id == "ws-1"

    with pytest.raises(ValidationError, match="workspace_id must be a non-empty string"):
        TenantBaseModel(workspace_id="")

    with pytest.raises(ValidationError, match="workspace_id must be a non-empty string"):
        TenantBaseModel(workspace_id="   ")


def test_scoped_filter_injects_and_validates_workspace_id() -> None:
    scoped = TenantScopedRepository._scoped_filter("acme", {"name": "general"})
    assert scoped == {"name": "general", "workspace_id": "acme"}

    with pytest.raises(TenantIsolationError):
        TenantScopedRepository._scoped_filter("", {"name": "general"})

    with pytest.raises(TenantIsolationError):
        TenantScopedRepository._scoped_filter("acme", {"workspace_id": "globex"})

    with pytest.raises(TenantIsolationError):
        TenantScopedRepository._scoped_filter("acme", {"$where": "this.x > 1"})


def test_validate_update_blocks_workspace_id_mutation() -> None:
    assert TenantScopedRepository._validate_update({"$set": {"name": "new"}}) == {
        "$set": {"name": "new"}
    }

    with pytest.raises(TenantIsolationError):
        TenantScopedRepository._validate_update({"$set": {"workspace_id": "globex"}})

    with pytest.raises(TenantIsolationError):
        TenantScopedRepository._validate_update({"workspace_id": "globex"})


@pytest.mark.asyncio
async def test_repository_rejects_mismatched_workspace_on_insert_and_delete(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = TenantScopedRepository(SampleItem)
    doc = SampleItem.model_construct(id=PydanticObjectId(), workspace_id="acme", name="hello")

    with pytest.raises(TenantIsolationError):
        await repo.insert("globex", doc)

    with pytest.raises(TenantIsolationError):
        await repo.save("globex", doc)

    fake_collection = MagicMock()
    fake_collection.delete_one = AsyncMock(return_value=MagicMock(deleted_count=1))
    monkeypatch.setattr(SampleItem, "get_pymongo_collection", lambda: fake_collection)

    deleted = await repo.delete_by_id("acme", doc.id)
    assert deleted == 1
    fake_collection.delete_one.assert_awaited_once_with(
        {"_id": doc.id, "workspace_id": "acme"}
    )
