"""Administrative creator/validator for the dedicated `ai_documents` collection.

This is intentionally separate from QdrantWriter.ensure_collection and from the
normal publication path. It never deletes, recreates or silently upgrades an
existing collection.
"""
from __future__ import annotations

from .qdrant_documents import (
    CollectionAbsent,
    CollectionSchema,
    QdrantDocuments,
    _collection,
    EXPECTED_DIM,
    EXPECTED_DISTANCE,
    PAYLOAD_INDEXES,
)


class DocumentCollectionAdmin:
    def __init__(self, client: QdrantDocuments):
        self.client = client

    def ensure(self, collection: str = "ai_documents", *,
               allow_create: bool = False) -> CollectionSchema:
        collection = _collection(collection)
        try:
            return self.client.inspect_schema(collection)
        except CollectionAbsent:
            if not allow_create:
                raise
        self._create(collection)
        return self.client.inspect_schema(collection)

    def _create(self, collection: str) -> None:
        self.client._request(
            "PUT", f"/collections/{collection}",
            {"vectors": {"size": EXPECTED_DIM, "distance": EXPECTED_DISTANCE}})
        for field in sorted(PAYLOAD_INDEXES):
            self.client._request(
                "PUT", f"/collections/{collection}/index?wait=true",
                {"field_name": field, "field_schema": "keyword"})
