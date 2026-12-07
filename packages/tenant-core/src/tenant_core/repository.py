from collections.abc import Mapping, Sequence
from typing import Any, Generic, TypeVar

from beanie import PydanticObjectId
from pymongo import ReturnDocument

from tenant_core.document import TenantDocument
from tenant_core.exceptions import TenantIsolationError

T = TypeVar("T", bound=TenantDocument)


class TenantScopedRepository(Generic[T]):
    """Repository enforcing strict workspace_id isolation on all MongoDB/Beanie operations."""

    def __init__(self, model: type[T]) -> None:
        if not issubclass(model, TenantDocument):
            raise TypeError(f"{model.__name__} must subclass TenantDocument")
        self.model = model

    @staticmethod
    def _require_workspace_id(workspace_id: str) -> str:
        if not isinstance(workspace_id, str) or not workspace_id.strip():
            raise TenantIsolationError("workspace_id is required and cannot be empty")
        return workspace_id.strip()

    @classmethod
    def _scoped_filter(
        cls, workspace_id: str, filter_query: Mapping[str, Any] | None = None
    ) -> dict[str, Any]:
        ws_id = cls._require_workspace_id(workspace_id)
        query = dict(filter_query or {})
        if "$where" in query:
            raise TenantIsolationError("$where queries are forbidden in tenant-scoped queries")
        if "workspace_id" in query and query["workspace_id"] != ws_id:
            raise TenantIsolationError(
                f"Filter workspace_id {query['workspace_id']!r} conflicts with scope {ws_id!r}"
            )
        query["workspace_id"] = ws_id
        return query

    @classmethod
    def _validate_update(cls, update_query: Mapping[str, Any]) -> dict[str, Any]:
        if not update_query:
            raise TenantIsolationError("Update payload cannot be empty")
        sanitized = dict(update_query)
        for key, value in sanitized.items():
            if key == "workspace_id":
                raise TenantIsolationError("Mutating workspace_id via update is forbidden")
            if isinstance(value, Mapping) and "workspace_id" in value:
                raise TenantIsolationError("Mutating workspace_id via update operator is forbidden")
        return sanitized

    @staticmethod
    def _coerce_object_id(document_id: PydanticObjectId | str) -> PydanticObjectId:
        if isinstance(document_id, PydanticObjectId):
            return document_id
        try:
            return PydanticObjectId(document_id)
        except Exception as exc:
            raise TenantIsolationError(f"Invalid document id: {document_id!r}") from exc

    async def get_by_id(
        self, workspace_id: str, document_id: PydanticObjectId | str
    ) -> T | None:
        oid = self._coerce_object_id(document_id)
        return await self.find_one(workspace_id, {"_id": oid})

    async def find_one(
        self, workspace_id: str, filter_query: Mapping[str, Any] | None = None
    ) -> T | None:
        scoped = self._scoped_filter(workspace_id, filter_query)
        return await self.model.find_one(scoped)

    async def find_many(
        self,
        workspace_id: str,
        filter_query: Mapping[str, Any] | None = None,
        *,
        sort: str | list[tuple[str, Any]] | None = None,
        skip: int = 0,
        limit: int | None = None,
    ) -> list[T]:
        scoped = self._scoped_filter(workspace_id, filter_query)
        cursor = self.model.find(scoped)
        if sort is not None:
            cursor = cursor.sort(sort)
        if skip:
            cursor = cursor.skip(skip)
        if limit is not None:
            cursor = cursor.limit(limit)
        return await cursor.to_list()

    async def count(
        self, workspace_id: str, filter_query: Mapping[str, Any] | None = None
    ) -> int:
        scoped = self._scoped_filter(workspace_id, filter_query)
        return await self.model.find(scoped).count()

    async def insert(self, workspace_id: str, document: T) -> T:
        ws_id = self._require_workspace_id(workspace_id)
        if document.workspace_id != ws_id:
            raise TenantIsolationError(
                f"Document workspace_id {document.workspace_id!r} does not match scope {ws_id!r}"
            )
        return await document.insert()

    async def insert_many(self, workspace_id: str, documents: Sequence[T]) -> list[T]:
        ws_id = self._require_workspace_id(workspace_id)
        for doc in documents:
            if doc.workspace_id != ws_id:
                raise TenantIsolationError(
                    f"Document workspace_id {doc.workspace_id!r} does not match scope {ws_id!r}"
                )
        if not documents:
            return []
        await self.model.insert_many(list(documents))
        return list(documents)

    async def update_one(
        self,
        workspace_id: str,
        filter_query: Mapping[str, Any],
        update_query: Mapping[str, Any],
    ) -> T | None:
        scoped = self._scoped_filter(workspace_id, filter_query)
        validated_update = self._validate_update(update_query)
        collection = self.model.get_pymongo_collection()
        updated_raw = await collection.find_one_and_update(
            scoped,
            validated_update,
            return_document=ReturnDocument.AFTER,
        )
        if updated_raw is None:
            return None
        return self.model.model_validate(updated_raw)

    async def update_by_id(
        self,
        workspace_id: str,
        document_id: PydanticObjectId | str,
        update_query: Mapping[str, Any],
    ) -> T | None:
        oid = self._coerce_object_id(document_id)
        return await self.update_one(workspace_id, {"_id": oid}, update_query)

    async def save(self, workspace_id: str, document: T) -> T:
        ws_id = self._require_workspace_id(workspace_id)
        if document.workspace_id != ws_id:
            raise TenantIsolationError(
                f"Document workspace_id {document.workspace_id!r} does not match scope {ws_id!r}"
            )
        if document.id is None:
            return await document.insert()
        collection = self.model.get_pymongo_collection()
        payload = document.model_dump(by_alias=True, exclude={"id"})
        updated_raw = await collection.find_one_and_replace(
            {"_id": document.id, "workspace_id": ws_id},
            payload,
            return_document=ReturnDocument.AFTER,
        )
        if updated_raw is None:
            raise TenantIsolationError(
                f"Document {document.id} not found in workspace {ws_id!r}"
            )
        return self.model.model_validate(updated_raw)

    async def delete_one(
        self, workspace_id: str, filter_query: Mapping[str, Any]
    ) -> int:
        scoped = self._scoped_filter(workspace_id, filter_query)
        collection = self.model.get_pymongo_collection()
        result = await collection.delete_one(scoped)
        return int(result.deleted_count)

    async def delete_by_id(
        self, workspace_id: str, document_id: PydanticObjectId | str
    ) -> int:
        oid = self._coerce_object_id(document_id)
        return await self.delete_one(workspace_id, {"_id": oid})

    async def delete_many(
        self, workspace_id: str, filter_query: Mapping[str, Any]
    ) -> int:
        scoped = self._scoped_filter(workspace_id, filter_query)
        collection = self.model.get_pymongo_collection()
        result = await collection.delete_many(scoped)
        return int(result.deleted_count)
