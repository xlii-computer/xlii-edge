"""MemoryAccount — credentialed index lifecycle (open-home P1b)."""

from __future__ import annotations

from types import SimpleNamespace

from xlii.storage_backend import CollectionsAccount, MemoryAccount


class _FakeColls:
    def __init__(self):
        self.created = []
        self.deleted = []

    def create(self, *, name, field_definitions):
        self.created.append((name, field_definitions))
        return SimpleNamespace(collection_id=f"coll-{len(self.created)}")

    def delete(self, collection_id):
        self.deleted.append(collection_id)

    def list(self, limit=500, pagination_token=None):
        return SimpleNamespace(collections=[], pagination_token=None)


def _clients(colls):
    return SimpleNamespace(xai=SimpleNamespace(collections=colls), team_id="t")


def test_collections_account_satisfies_protocol():
    """source: shape"""
    assert isinstance(CollectionsAccount(_clients(_FakeColls())), MemoryAccount)


def test_collections_account_create_returns_string_id():
    """source: shape"""
    colls = _FakeColls()
    account = CollectionsAccount(_clients(colls))
    cid = account.create_index("xlii/demo", spec=[{"key": "k"}])
    assert cid == "coll-1"
    assert colls.created[0][0] == "xlii/demo"


def test_collections_account_delete_and_list():
    """source: shape"""
    class _ListColls(_FakeColls):
        def list(self, limit=500, pagination_token=None):
            return SimpleNamespace(
                collections=[SimpleNamespace(collection_id="c1", collection_name="n1")],
                pagination_token=None,
            )

    colls = _ListColls()
    account = CollectionsAccount(_clients(colls))
    assert account.list_indexes() == {"c1": "n1"}
    account.delete_index("c1")
    assert colls.deleted == ["c1"]
