from types import SimpleNamespace

import pytest
from zep_cloud import BatchAddItem, NotFoundError

from app.services.graph_builder import BatchSubmission, GraphBuilderService
from app.utils import zep
from app.utils.local_graph import LocalGraphClient
from app.utils.zep_paging import fetch_all_nodes


class TestExtractor:
    __test__ = False

    def __init__(self):
        self.reject = True

    def chat_json(self, messages, **kwargs):
        if self.reject and "第二段" in messages[-1]["content"]:
            raise ValueError("测试抽取失败")
        return {
            "entities": [
                {"name": "李平", "type": "Person", "summary": "居民"},
                {"name": "青石公园", "type": "Place", "summary": "绿色公共空间"},
            ],
            "relationships": [
                {"source": "李平", "target": "青石公园", "type": "SUPPORTS", "fact": "李平支持青石公园扩建"},
            ],
        }


def test_sqlite_batch_failure_retry_search_and_reopen(tmp_path, monkeypatch):
    path = tmp_path / "graph.sqlite3"
    extractor = TestExtractor()
    client = LocalGraphClient(path, llm=extractor)
    monkeypatch.setattr(zep.Config, "GRAPH_BACKEND", "sqlite")
    monkeypatch.setattr(zep.Config, "ZEP_API_KEY", None)
    monkeypatch.setattr(zep, "_local_client", client)
    monkeypatch.setattr(zep, "Zep", lambda **kwargs: pytest.fail("Local backend created a Cloud transport"))
    builder = GraphBuilderService()
    assert builder.client is client

    graph_id = builder.create_graph("本地知识图谱")
    client.graph.set_ontology(
        graph_ids=[graph_id],
        entities={
            "Person": SimpleNamespace(model_fields={}),
            "Place": SimpleNamespace(model_fields={}),
        },
    )
    chunks = ["第一段", "第二段"]
    submission = builder.add_text_batches(graph_id, chunks, batch_size=1)
    assert isinstance(submission, BatchSubmission)
    client.pending.join()
    assert client.batch.get(batch_id=submission.batch_id).status == "partial"
    assert client.batch.list_items(batch_id=submission.batch_id).items[1].error == {
        "message": "测试抽取失败"
    }
    with pytest.raises(RuntimeError, match="测试抽取失败"):
        builder._wait_for_batch(submission)

    extractor.reject = False
    resumed = builder.add_text_batches(graph_id, chunks, batch_size=1)
    assert resumed == submission
    client.pending.join()
    assert builder._wait_for_batch(resumed) == submission.episode_uuids
    assert len(fetch_all_nodes(client, graph_id, page_size=1)) == 2
    graph = builder.get_graph_data(graph_id)
    assert graph["edge_count"] == 1
    assert set(graph["edges"][0]["episodes"]) == set(submission.episode_uuids)
    assert client.graph.search(graph_id=graph_id, query="青石公园扩建").edges[0].fact == "李平支持青石公园扩建"

    activity_args = dict(
        graph_id=graph_id, type="text", data="李平建议在南门加装路灯",
        created_at="2026-11-30T12:00:00Z", metadata={"source": "mirofish_simulation"},
    )
    event = client.graph.add(**activity_args)
    assert event.processed
    assert client.graph.add(**activity_args).uuid_ == event.uuid_
    assert client.graph.search(graph_id=graph_id, query="加装路灯").edges[0].episodes == [event.uuid_]
    client.close()

    reopened = LocalGraphClient(path, llm=extractor)
    try:
        assert len(fetch_all_nodes(reopened, graph_id)) == 2
        assert reopened.graph.episode.get(event.uuid_).processed
        assert reopened.batch.get(batch_id=submission.batch_id).status == "succeeded"
        reopened.graph.delete(graph_id)
        with pytest.raises(NotFoundError):
            reopened.graph.episode.get(event.uuid_)
        with pytest.raises(NotFoundError):
            reopened.batch.get(batch_id=submission.batch_id)
    finally:
        reopened.close()


def test_sqlite_resumes_processing_episode_on_startup(tmp_path):
    path = tmp_path / "graph.sqlite3"
    client = LocalGraphClient(path, llm=TestExtractor())
    graph_id = "resume-test"
    client.graph.create(graph_id=graph_id)
    batch = client.batch.create(metadata={
        "graph_id": graph_id, "mirofish_operation_id": "operation", "chunk_count": 1,
    })
    item, = client.batch.add(batch_id=batch.batch_id, items=[
        BatchAddItem(type="graph_episode", graph_id=graph_id, data="第一段", data_type="text",
                     metadata={"chunk_index": 0, "mirofish_operation_id": "operation"}),
    ])
    with client.write() as db:
        db.execute("UPDATE batches SET started = 1 WHERE id = ?", (batch.batch_id,))
        db.execute("UPDATE episodes SET status = 'processing' WHERE id = ?", (item.episode_uuid,))
    client.close()

    reopened = LocalGraphClient(path, llm=TestExtractor())
    try:
        reopened.pending.join()
        assert reopened.batch.get(batch_id=batch.batch_id).status == "succeeded"
        assert reopened.graph.episode.get(item.episode_uuid).processed
    finally:
        reopened.close()
