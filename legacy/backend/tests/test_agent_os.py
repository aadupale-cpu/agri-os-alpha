"""Mission M2 verification suite: Multi-provider LLM router, SKILL.md loader, MCP, and LangGraph HITL."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
import pytest

from app.agent_os.graph import build_agent_graph, resume_hitl, truncate_tool_output
from app.agent_os.mcp_server import LocalMCPServer, SchemaValidationError, validate_flat_gbnf_schema
from app.agent_os.router import (
    LLMRouterError,
    MultiProviderLLMRouter,
    ProviderSpec,
    parse_sse_lines,
    sanitize_request_for_provider,
)
from app.agent_os.skill_loader import SkillLoader
from app.db.connection import init_db

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_all_six_skills_validate_and_lazy_load() -> None:
    loader = SkillLoader(REPO_ROOT / ".farm-os")
    index = loader.load_index()
    expected = {
        "crop-planner",
        "mushroom-lab",
        "livestock-vet",
        "fiber-lot-qc",
        "csa-packer",
        "structure-planner",
    }
    assert set(index.keys()) == expected
    for meta in index.values():
        assert 1 <= len(meta.description) <= 1024
        assert meta.approx_meta_tokens < 250

    loaded = loader.activate_skill("structure-planner")
    assert "agritourism" in loaded.body.lower()
    assert loaded.approx_body_tokens < 5000

    # Recency-gated memory index works
    mem = loader.resolve_memory_entries("SQLite")
    assert len(mem) >= 1


def test_groq_parameter_stripping_and_openrouter_rules() -> None:
    groq_spec = ProviderSpec("groq", "https://api.groq.com/openai/v1", "llama-3.3-70b-versatile", "GROQ_API_KEY")
    raw = {
        "messages": [{"role": "user", "name": "farmer_bob", "content": "Hello"}],
        "logprobs": True,
        "logit_bias": {"123": 1},
        "top_logprobs": 5,
        "n": 3,
        "response_format": {"type": "json_schema", "json_schema": {"name": "out", "schema": {}}},
    }
    clean, _ = sanitize_request_for_provider("groq", raw, groq_spec)
    assert "logprobs" not in clean
    assert "logit_bias" not in clean
    assert "top_logprobs" not in clean
    assert "name" not in clean["messages"][0]
    assert clean["n"] == 1
    assert clean["response_format"]["json_schema"]["strict"] is True

    # OpenRouter enforces org-prefixed slug and zero-dollar budget purity
    or_spec = ProviderSpec(
        "openrouter",
        "https://openrouter.ai/api/v1",
        "meta-llama/llama-3.3-70b-instruct:free",
        "OPENROUTER_API_KEY",
        zero_dollar_budget=True,
    )
    with pytest.raises(LLMRouterError):
        sanitize_request_for_provider("openrouter", {"model": "no-org-slug", "messages": []}, or_spec)
    with pytest.raises(LLMRouterError):
        sanitize_request_for_provider(
            "openrouter",
            {
                "model": "meta-llama/llama-3.3-70b-instruct:free",
                "messages": [],
                "extra_body": {"models": ["meta-llama/llama-3.3-70b-instruct:free", "openai/gpt-4o"]},
            },
            or_spec,
        )


def test_openrouter_sse_comment_handling_and_gemini_index_normalization() -> None:
    sse_lines = [
        ": OPENROUTER PROCESSING",
        "",
        'data: {"choices":[{"delta":{"tool_calls":[{"id":"call_1","function":{"name":"foo"}}]}}]}',
        ": keepalive",
        "data: [DONE]",
    ]
    events = parse_sse_lines(sse_lines, provider_id="google_gemini")
    assert len(events) == 1
    assert events[0]["choices"][0]["delta"]["tool_calls"][0]["index"] == 0


@pytest.mark.asyncio
async def test_router_failover_429_503_offline_to_local_llama(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GROQ_API_KEY", "test-groq-key")
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-or-key")
    monkeypatch.setenv("GEMINI_API_KEY", "test-gem-key")
    monkeypatch.setenv("NVIDIA_API_KEY", "test-nim-key")

    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        calls.append(url)
        if "api.groq.com" in url:
            return httpx.Response(429, json={"error": "rate_limited"}, request=request)
        if "openrouter.ai" in url:
            return httpx.Response(503, json={"error": "upstream_unavailable"}, request=request)
        if "googleapis.com" in url:
            raise httpx.ConnectError("Network offline", request=request)
        if "integrate.api.nvidia.com" in url:
            return httpx.Response(503, json={"error": "nim_overloaded"}, request=request)
        if "localhost:8080" in url:
            return httpx.Response(
                200,
                json={"choices": [{"message": {"role": "assistant", "content": "local_ok"}}]},
                request=request,
            )
        raise AssertionError(f"Unexpected URL: {url}")

    router = MultiProviderLLMRouter(transport=httpx.MockTransport(handler))

    # Fast tier: groq (429) -> openrouter (503) -> local_llama (200)
    res_fast = await router.chat_completions(
        [{"role": "user", "content": "Check bed overlaps"}],
        profile="cloud_burst",
        tier="fast",
    )
    assert res_fast["choices"][0]["message"]["content"] == "local_ok"
    assert res_fast["_router_meta"]["provider_id"] == "local_llama"
    assert router.is_on_cooldown("groq") is True
    assert router.is_on_cooldown("openrouter") is True

    # Deep tier: gemini (offline ConnectError) -> nvidia_nim (503) -> openrouter (cooldown) -> local_llama (200)
    res_deep = await router.chat_completions(
        [{"role": "user", "content": "Plan greenhouse"}],
        profile="cloud_burst",
        tier="deep",
    )
    assert res_deep["_router_meta"]["provider_id"] == "local_llama"

    # Offline private profile makes zero external calls
    calls.clear()
    res_priv = await router.chat_completions(
        [{"role": "user", "content": "Offline query"}],
        profile="offline_private",
    )
    assert res_priv["_router_meta"]["provider_id"] == "local_llama"
    assert all("localhost:8080" in u for u in calls)


def test_mcp_flat_schemas_and_intent_routing() -> None:
    conn = init_db(":memory:")
    server = LocalMCPServer(conn)
    for tool in server.list_all_tools():
        validate_flat_gbnf_schema(tool.input_schema)

    routed = server.route_tools_for_intent("Check mushroom BE% and trace contamination lineage", max_tools=5)
    assert 1 <= len(routed) <= 5
    names = {t["function"]["name"] for t in routed}
    assert "calc_mushroom_be" in names

    with pytest.raises(SchemaValidationError):
        validate_flat_gbnf_schema({"type": "object", "properties": {"a": {"$ref": "#/defs/x"}}, "additionalProperties": False})


def test_langgraph_hitl_interrupt_blocks_writes_and_max_repeats() -> None:
    conn = init_db(":memory:")
    conn.execute("INSERT INTO assets (id, asset_type, name) VALUES ('bed-1', 'bed', 'Bed 1')")
    conn.commit()
    server = LocalMCPServer(conn)

    # 1. Mutating tool pauses at interrupt(), does not write until approved
    def mutating_planner(state: dict[str, Any], _tools: list[dict[str, Any]]) -> dict[str, Any]:
        if not state.get("tool_results"):
            return {
                "tool_call": {
                    "name": "log_pesticide_input",
                    "args": {
                        "asset_id": "bed-1",
                        "occurred_at": "2026-06-01",
                        "rei_until": "2026-06-03",
                        "phi_until": "2026-06-10",
                        "notes": "Neem spray",
                    },
                }
            }
        return {"final_answer": "Spray logged."}

    graph = build_agent_graph(server, mutating_planner)
    tid = "thread-hitl-1"
    paused = graph.invoke(
        {"prompt": "Log neem spray on bed-1", "focus_mode": "production"},
        config={"configurable": {"thread_id": tid}},
    )
    assert "__interrupt__" in paused
    # Confirm database has NOT been mutated before approval
    assert conn.execute("SELECT COUNT(*) FROM logs").fetchone()[0] == 0

    # Approve via HITL resume -> now database write executes
    resumed = resume_hitl(graph, tid, approved=True)
    assert resumed["final_answer"] == "Spray logged."
    assert conn.execute("SELECT COUNT(*) FROM logs").fetchone()[0] == 1

    # 2. MaxRepeats halts identical tool+args loops cleanly
    def looping_planner(_state: dict[str, Any], _tools: list[dict[str, Any]]) -> dict[str, Any]:
        return {
            "tool_call": {
                "name": "query_bed_overlaps",
                "args": {"bed_asset_id": "bed-1", "bed_start_date": "2026-05-01", "bed_end_date": "2026-06-01"},
            }
        }

    loop_graph = build_agent_graph(server, looping_planner, max_repeats=2)
    halted = loop_graph.invoke(
        {"prompt": "Check overlaps", "focus_mode": "production"},
        config={"configurable": {"thread_id": "thread-loop-1"}},
    )
    assert halted["halted_reason"] is not None
    assert "MAX_REPEATS" in halted["halted_reason"]

    # 3. Output truncation caps >4000 chars
    long_out = truncate_tool_output("x" * 6000)
    assert len(long_out) <= 4000
    assert "TRUNCATED" in long_out
