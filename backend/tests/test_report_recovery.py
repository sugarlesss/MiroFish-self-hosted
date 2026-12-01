import httpx
import pytest
from openai import APIConnectionError

from app.config import Config
from app.services import report_agent
from app.services.report_agent import (
    Report, ReportAgent, ReportManager, ReportOutline, ReportSection, ReportStatus,
)


@pytest.mark.parametrize("marker", ["｜DSML｜", "｜｜DSML｜｜"])
def test_report_parses_deepseek_tool_calls(marker):
    agent = ReportAgent("graph", "simulation", "scenario", llm_client=object(), zep_tools=object())
    prefix = f"<{marker} calls>"
    suffix = f"</{marker} calls>"
    wrapped = (
        f'{prefix}<{marker} invoke name="tool_call">'
        f'<{marker} parameter name="name" string="true">panorama_search</{marker} parameter>'
        f'<{marker} parameter name="parameters" string="false">'
        f'{{"query":"澄清","include_expired":true}}</{marker} parameter>'
        f'</{marker} invoke>{suffix}'
    )
    direct = (
        f'{prefix}<{marker} invoke name="quick_search">'
        f'<{marker} parameter name="query" string="true">咨询</{marker} parameter>'
        f'<{marker} parameter name="limit" string="false">10</{marker} parameter>'
        f'</{marker} invoke>{suffix}'
    )
    assert agent._parse_tool_calls(wrapped + direct) == [
        {"name": "panorama_search", "parameters": {"query": "澄清", "include_expired": True}},
        {"name": "quick_search", "parameters": {"query": "咨询", "limit": 10}},
    ]
    assert agent._parse_tool_calls(direct.replace(">10<", ">invalid<")) == []
    assert agent._parse_tool_calls(direct.replace("quick_search", "unknown_tool")) == []
    nested = (
        f'{prefix}<{marker} invoke name="quick_search">'
        f'<{marker} parameter name="parameters" string="false">'
        f'{{"query":"核实","limit":4}}</{marker} parameter>'
        f'</{marker} invoke>{suffix}'
    )
    assert agent._parse_tool_calls(nested) == [
        {"name": "quick_search", "parameters": {"query": "核实", "limit": 4}},
    ]
    hybrid = (
        '<tool_call>{"name":"quick_search","parameters":{"parameters":{"query":"消息"}}}'
        f'</{marker} parameter></{marker} invoke>{suffix}'
    )
    assert agent._parse_tool_calls(hybrid) == [
        {"name": "quick_search", "parameters": {"query": "消息"}},
    ]
    assert agent._contains_tool_markup(f"{prefix}<broken>{suffix}")


def test_report_retries_connection_error_once(monkeypatch):
    class Client:
        calls = 0

        def chat(self, **_kwargs):
            self.calls += 1
            if self.calls == 1:
                raise APIConnectionError(request=httpx.Request("POST", "https://example.invalid"))
            return "正文"

    monkeypatch.setattr(report_agent.time, "sleep", lambda _: None)
    client = Client()
    agent = ReportAgent("graph", "simulation", "scenario", llm_client=client, zep_tools=object())
    assert agent._chat_for_section([], "标题") == "正文"
    assert client.calls == 2


@pytest.mark.parametrize("interrupted", [False, True])
def test_resume_preserves_saved_chapters(monkeypatch, tmp_path, interrupted):
    monkeypatch.setattr(Config, "UPLOAD_FOLDER", str(tmp_path))
    monkeypatch.setattr(ReportManager, "REPORTS_DIR", str(tmp_path / "reports"))
    report_id = "report_abcdefabcdef"
    outline = ReportOutline("大纲", "摘要", [ReportSection("第一节"), ReportSection("第二节")])
    saved = Report(
        report_id, "simulation", "graph", "scenario",
        ReportStatus.GENERATING if interrupted else ReportStatus.FAILED,
        outline=outline, created_at="2026-12-01T09:00:00", error="Connection error."
    )
    ReportManager.save_report(saved)
    first_path = tmp_path / "reports" / report_id / "section_01.md"
    ReportManager.save_section(report_id, 1, ReportSection("第一节", "已保存正文"))
    original = first_path.read_bytes()
    if interrupted:
        log_path = tmp_path / "reports" / report_id / "agent_log.jsonl"
        log_path.write_text('{"action": "section_start"}\n{"action":', encoding="utf-8")
        ReportManager.recover_interrupted_reports()
        ReportManager.recover_interrupted_reports()
        assert ReportManager.get_report(report_id).status == ReportStatus.FAILED
        assert ReportManager.get_progress(report_id)["completed_sections"] == ["第一节"]
        assert [event["action"] for event in ReportManager.get_agent_log_stream(report_id)] == [
            "section_start", "section_complete", "error",
        ]
    agent = ReportAgent("graph", "simulation", "scenario", llm_client=object(), zep_tools=object())

    def generate_section(**kwargs):
        assert kwargs["section_index"] == 2
        assert kwargs["previous_sections"] == ["## 第一节\n\n已保存正文"]
        return "续写正文"

    monkeypatch.setattr(agent, "_generate_section_react", generate_section)
    result = agent.generate_report(report_id=report_id, resume=True)
    assert result.report_id == report_id
    assert result.status == ReportStatus.COMPLETED
    assert result.created_at == saved.created_at
    assert result.error is None
    assert first_path.read_bytes() == original
    assert "续写正文" in result.markdown_content
