"""Unit tests for the db/ service layer: schemas, Memgraph and Qdrant clients.

All external services are faked — no Memgraph/Qdrant server is required.
"""
from __future__ import annotations

import asyncio

import pytest
from pydantic import ValidationError

from db.schemas import (
    DarknetForumPostNode,
    DomainNode,
    EdgeSchema,
    EdgeType,
    EmailNode,
    GraphEdgeResponse,
    GraphNodeResponse,
    GraphResponse,
    HashNode,
    IPNode,
    NodeLabel,
    PersonNode,
    SocialHandleNode,
    TransformRequest,
    TransformResult,
    WalletNode,
)

# ── node schemas ────────────────────────────────────────────────────────────


def test_domain_node_normalizes_and_validates():
    node = DomainNode(value="Example.COM")
    assert node.value == "example.com"
    assert node.label == NodeLabel.DOMAIN
    with pytest.raises(ValidationError):
        DomainNode(value="not a domain!")


def test_ip_node_validates():
    assert IPNode(value="8.8.8.8").ip_version == 4
    with pytest.raises(ValidationError):
        IPNode(value="999.1.1.1")


def test_email_node_normalizes():
    assert EmailNode(value="User@Example.COM").value == "user@example.com"
    with pytest.raises(ValidationError):
        EmailNode(value="no-at-sign")


def test_hash_node_accepts_md5_sha1_sha256():
    assert HashNode(value="A" * 32).hash_type == "sha256"  # default
    assert HashNode(value="a" * 40).value == "a" * 40
    assert HashNode(value="b" * 64).value == "b" * 64
    with pytest.raises(ValidationError):
        HashNode(value="zz")


def test_wallet_node_rejects_short_addresses():
    assert WalletNode(value="1A1zP1eP5QGefi2DMPTfTL5SLmv7DivfNa").blockchain == "bitcoin"
    with pytest.raises(ValidationError):
        WalletNode(value="short")


def test_person_and_handle_and_post_nodes():
    assert PersonNode(value="  Ada Lovelace ").value == "Ada Lovelace"
    with pytest.raises(ValidationError):
        PersonNode(value=" x ")
    assert SocialHandleNode(value="osintuser").value == "@osintuser"
    assert DarknetForumPostNode(value=" post-1 ").value == "post-1"
    with pytest.raises(ValidationError):
        DarknetForumPostNode(value="   ")


def test_edge_and_graph_response_schemas():
    edge = EdgeSchema(source_id="a", target_id="b", edge_type=EdgeType.RESOLVES_TO)
    assert edge.confidence == 1.0
    with pytest.raises(ValidationError):
        EdgeSchema(source_id="a", target_id="b", edge_type="NOT_AN_EDGE")
    graph = GraphResponse(
        nodes=[GraphNodeResponse(id="1", label="Domain", value="example.com", properties={})],
        edges=[GraphEdgeResponse(source="1", target="2", type="RESOLVES_TO", properties={})],
        total_nodes=1,
        total_edges=1,
    )
    assert graph.total_nodes == 1


def test_transform_request_and_result_schemas():
    req = TransformRequest(transform_name="dns_resolution", entity_type=NodeLabel.DOMAIN, entity_value="example.com")
    assert req.parameters == {}
    result = TransformResult(transform_name="dns_resolution", status="success")
    assert result.new_nodes == [] and result.execution_time_ms == 0.0
    result = TransformResult(transform_name="x", status="error", error_message="boom")
    assert result.error_message == "boom"


# ── Memgraph client ─────────────────────────────────────────────────────────


class _FakeResult:
    def __init__(self, data=None):
        self._data = data or []

    async def data(self):
        return self._data


class _FakeSession:
    def __init__(self, results: dict[str, list] | None = None):
        self.results = results or {}
        self.run_queries: list[tuple[str, dict]] = []

    async def run(self, query: str, parameters: dict | None = None):
        self.run_queries.append((query, parameters or {}))
        if (parameters or {}).get("node_id") == "missing":
            return _FakeResult([])
        for key, value in self.results.items():
            if key in query:
                return _FakeResult(value)
        return _FakeResult([])

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    def begin_transaction(self):
        return self  # tx == session for these tests


class _FakeDriver:
    def __init__(self, results: dict[str, list] | None = None):
        self.results = results or {}
        self.closed = False
        self.verified = False

    def session(self, database: str = "memgraph"):
        return _FakeSession(self.results)

    async def verify_connectivity(self):
        self.verified = True

    async def close(self):
        self.closed = True


def test_memgraph_client_connect_and_queries(monkeypatch):
    from db import memgraph as memgraph_mod

    record = {"id": "n1", "n": {"id": "n1", "value": "x"},
              "labels": ["Domain"], "props": {"value": "x"}}
    fake_driver = _FakeDriver({"MATCH": [record], "MERGE": [record]})
    monkeypatch.setattr(
        memgraph_mod.AsyncGraphDatabase, "driver", lambda *a, **k: fake_driver, raising=False
    )

    async def scenario():
        client = memgraph_mod.MemgraphClient()
        await client.connect()
        assert fake_driver.verified

        records = await client.execute_query("MATCH (n) RETURN n")
        assert records and records[0]["id"] == "n1"

        await client.execute_write("CREATE (n:X)", {})
        await client.execute_transaction([("MATCH (n) RETURN n", {})])

        node = await client.get_node_by_id("n1")
        assert node["id"] == "n1"
        assert await client.get_node_by_id("missing") is None

        neighbors = await client.get_neighbors("n1", depth=2, limit=5)
        assert isinstance(neighbors, list)

        graph = await client.get_full_graph(limit=10)
        assert set(graph) == {"nodes", "edges"}

        created = await client.create_node("Domain", {"value": "example.com"})
        assert created["id"] == "n1"

        await client.create_edge("n1", "n2", "RESOLVES_TO", {"since": 2026})
        await client.create_edge("n1", "n2", "RESOLVES_TO")  # no properties branch

        await client.disconnect()
        assert fake_driver.closed

    asyncio.run(scenario())


def test_memgraph_session_connects_lazily(monkeypatch):
    from db import memgraph as memgraph_mod

    fake_driver = _FakeDriver()
    monkeypatch.setattr(
        memgraph_mod.AsyncGraphDatabase, "driver", lambda *a, **k: fake_driver, raising=False
    )

    async def scenario():
        client = memgraph_mod.MemgraphClient()
        assert client._driver is None
        async with client.session() as session:
            assert isinstance(session, _FakeSession)
        assert fake_driver.verified  # session() triggered connect()

    asyncio.run(scenario())


def test_get_memgraph_singleton(monkeypatch):
    from db import memgraph as memgraph_mod

    fake_driver = _FakeDriver()
    monkeypatch.setattr(
        memgraph_mod.AsyncGraphDatabase, "driver", lambda *a, **k: fake_driver, raising=False
    )
    monkeypatch.setattr(memgraph_mod, "_memgraph_instance", None)

    async def scenario():
        first = await memgraph_mod.get_memgraph()
        second = await memgraph_mod.get_memgraph()
        assert first is second

    asyncio.run(scenario())


# ── Qdrant client ───────────────────────────────────────────────────────────


class _FakeScoredPoint:
    def __init__(self, id, score, payload):
        self.id = id
        self.score = score
        self.payload = payload


class _FakeQdrant:
    def __init__(self):
        self.collections: list[str] = []
        self.upserts: list[dict] = []
        self.deletes: list[dict] = []
        self.searches: list[dict] = []

    async def get_collections(self):
        class Collections:
            def __init__(self, names):
                self.collections = [type("Col", (), {"name": n})() for n in names]

        return Collections(self.collections)

    async def create_collection(self, collection_name, vectors_config):
        self.collections.append(collection_name)

    async def upsert(self, collection_name, points):
        self.upserts.append({"collection": collection_name, "points": points})

    async def search(self, collection_name, query_vector, query_filter=None, limit=10, score_threshold=None):
        self.searches.append({"filter": query_filter, "limit": limit})
        return [
            _FakeScoredPoint("p1", 0.9, {"entity_type": "ip", "value": "1.2.3.4"}),
            _FakeScoredPoint("p2", 0.8, {"entity_type": "domain", "value": "example.com"}),
        ]

    async def delete(self, collection_name, points_selector):
        self.deletes.append({"collection": collection_name, "points": points_selector})


def test_qdrant_service_lifecycle(monkeypatch):
    from db import qdrant_client as qdrant_mod

    fake = _FakeQdrant()
    monkeypatch.setattr(qdrant_mod, "QdrantAsyncClient", lambda **k: fake, raising=False)
    monkeypatch.setattr(qdrant_mod, "_qdrant_instance", None)

    async def scenario():
        service = await qdrant_mod.get_qdrant()
        assert service is await qdrant_mod.get_qdrant()  # singleton
        assert service.COLLECTION_NAME in fake.collections  # collection ensured

        point_id = await service.upsert_entity("domain", "Example.com", [0.1] * 384, {"src": "test"})
        assert point_id == service._generate_point_id("domain", "Example.com")
        assert fake.upserts and fake.upserts[0]["points"][0].id == point_id

        results = await service.search_similar([0.1] * 384, entity_type="ip", limit=5)
        assert results[0]["entity_type"] == "ip"
        assert fake.searches[-1]["filter"] is not None

        # no entity_type → no filter
        await service.search_similar([0.1] * 384)
        assert fake.searches[-1]["filter"] is None

        correlations = await service.find_correlations([0.1] * 384, exclude_types=["ip"])
        assert [c["entity_type"] for c in correlations] == ["domain"]  # ip excluded
        assert correlations[0]["correlation_strength"] == 0.8

        await service.delete_entity("domain", "Example.com")
        assert fake.deletes

        # deterministic ids
        assert service._generate_point_id("a", "b") == service._generate_point_id("a", "b")
        assert service._generate_point_id("a", "b") != service._generate_point_id("b", "a")

    asyncio.run(scenario())


# ── Celery workers ──────────────────────────────────────────────────────────


def test_celery_app_configuration():
    from workers.celery_app import celery_app

    assert celery_app.main  # app boots
    assert celery_app.conf.task_serializer == "json"
    assert celery_app.conf.enable_utc is True


def test_execute_transform_task_unknown_transform():
    from workers.tasks import execute_transform_task

    result = execute_transform_task.apply(args=("does_not_exist", "example.com", {}))
    assert result.result["status"] == "error"
    assert "not found" in result.result["message"]


def test_execute_transform_task_runs_known_transform():
    from workers.tasks import execute_transform_task

    result = execute_transform_task.apply(args=("dns_resolution", "example.com", {"record_types": ["A"]}))
    # The task returns a serialized TransformResult (success or handled error).
    assert result.result is not None
    assert "transform_name" in result.result or result.result.get("status") == "error"


def test_broadcast_transform_result_swallows_errors():
    from workers.tasks import _broadcast_transform_result

    # Redis is not running in CI: publication must fail silently.
    _broadcast_transform_result({"status": "success"})
