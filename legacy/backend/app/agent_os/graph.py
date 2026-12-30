"""Founder OS LangGraph StateGraph with HITL interrupt(), loop budgets, and concurrency cap (SPEC.md Sec 5)."""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Callable
from typing import Any, TypedDict

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from app.agent_os.mcp_server import LocalMCPServer

MAX_STEPS = 8
MAX_REPEATS = 2
MAX_TOTAL_TOKENS = 24000
RUN_TIMEOUT_SEC = 120
MAX_TOOL_OUTPUT_CHARS = 4000


class AgentLoopState(TypedDict, total=False):
    prompt: str
    focus_mode: str
    step_count: int
    total_tokens: int
    started_at: float
    call_counts: dict[str, int]
    pending_tool_call: dict[str, Any] | None
    tool_results: list[dict[str, Any]]
    final_answer: str | None
    halted_reason: str | None


def truncate_tool_output(payload: Any, limit: int = MAX_TOOL_OUTPUT_CHARS) -> str:
    """Truncate any single tool output above 4,000 characters with a summary pointer."""
    raw = payload if isinstance(payload, str) else json.dumps(payload, default=str)
    if len(raw) <= limit:
        return raw
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]
    head = raw[: limit - 96]
    return f"{head}... [TRUNCATED: {len(raw)} chars total, summary_ref=sha256:{digest}]"


def _tool_call_hash(name: str, args: dict[str, Any]) -> str:
    canonical = json.dumps({"name": name, "args": args}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


PlannerFn = Callable[[AgentLoopState, list[dict[str, Any]]], dict[str, Any]]


def build_agent_graph(
    mcp_server: LocalMCPServer,
    planner_fn: PlannerFn,
    *,
    max_steps: int = MAX_STEPS,
    max_repeats: int = MAX_REPEATS,
    max_total_tokens: int = MAX_TOTAL_TOKENS,
    run_timeout_sec: float = RUN_TIMEOUT_SEC,
    checkpointer: Any | None = None,
):
    """Compile LangGraph StateGraph with mandatory HITL interrupt() on mutating tools and hard loop caps."""

    def plan_node(state: AgentLoopState) -> AgentLoopState:
        started_at = state.get("started_at") or time.monotonic()
        step_count = int(state.get("step_count", 0))
        total_tokens = int(state.get("total_tokens", 0))

        if step_count >= max_steps:
            return {
                "halted_reason": f"MAX_STEPS ({max_steps}) reached",
                "final_answer": "Stopped: maximum reasoning step budget reached.",
                "pending_tool_call": None,
            }
        if total_tokens >= max_total_tokens:
            return {
                "halted_reason": f"MAX_TOTAL_TOKENS ({max_total_tokens}) reached",
                "final_answer": "Stopped: token budget exhausted.",
                "pending_tool_call": None,
            }
        if (time.monotonic() - started_at) > run_timeout_sec:
            return {
                "halted_reason": f"RUN_TIMEOUT_SEC ({run_timeout_sec}s) exceeded",
                "final_answer": "Stopped: run timeout exceeded.",
                "pending_tool_call": None,
            }

        routed_tools = mcp_server.route_tools_for_intent(state.get("prompt", ""), max_tools=5)
        decision = planner_fn(state, routed_tools)
        added_tokens = int(decision.get("tokens_used", 200))
        next_tokens = total_tokens + added_tokens

        if decision.get("tool_call"):
            tc = decision["tool_call"]
            sig = _tool_call_hash(tc["name"], tc.get("args", {}))
            counts = dict(state.get("call_counts") or {})
            next_count = counts.get(sig, 0) + 1
            counts[sig] = next_count
            if next_count > max_repeats:
                return {
                    "step_count": step_count + 1,
                    "total_tokens": next_tokens,
                    "started_at": started_at,
                    "call_counts": counts,
                    "pending_tool_call": None,
                    "halted_reason": f"MAX_REPEATS ({max_repeats}) exceeded for tool '{tc['name']}'",
                    "final_answer": f"Stopped: identical tool call '{tc['name']}' repeated more than {max_repeats} times.",
                }
            return {
                "step_count": step_count + 1,
                "total_tokens": next_tokens,
                "started_at": started_at,
                "call_counts": counts,
                "pending_tool_call": tc,
            }

        return {
            "step_count": step_count + 1,
            "total_tokens": next_tokens,
            "started_at": started_at,
            "pending_tool_call": None,
            "final_answer": decision.get("final_answer", "Done."),
        }

    def tool_node(state: AgentLoopState) -> AgentLoopState:
        tc = state.get("pending_tool_call")
        if not tc:
            return {}
        tool_name = tc["name"]
        tool_args = tc.get("args") or {}
        spec = mcp_server.get_tool(tool_name)
        results = list(state.get("tool_results") or [])

        if spec.mutating:
            # Mandatory HITL interrupt() approval gate for every mutating tool
            approval = interrupt(
                {
                    "type": "hitl_approval_required",
                    "tool_name": tool_name,
                    "tool_args": tool_args,
                    "focus_mode": state.get("focus_mode", "production"),
                    "message": f"Approve mutating action '{tool_name}'?",
                }
            )
            approved = bool(approval.get("approved")) if isinstance(approval, dict) else bool(approval)
            if not approved:
                results.append(
                    {
                        "tool": tool_name,
                        "status": "rejected_by_human",
                        "output": f"Human rejected '{tool_name}'",
                    }
                )
                return {
                    "pending_tool_call": None,
                    "tool_results": results,
                    "final_answer": f"Action '{tool_name}' cancelled by operator.",
                }

        raw_out = mcp_server.execute_tool(tool_name, tool_args)
        truncated = truncate_tool_output(raw_out)
        results.append({"tool": tool_name, "status": "ok", "output": truncated})
        return {"pending_tool_call": None, "tool_results": results}

    def route_after_plan(state: AgentLoopState) -> str:
        if state.get("halted_reason") or state.get("final_answer") is not None:
            return END
        if state.get("pending_tool_call"):
            return "tool"
        return END

    def route_after_tool(state: AgentLoopState) -> str:
        if state.get("final_answer") is not None:
            return END
        return "plan"

    builder = StateGraph(AgentLoopState)
    builder.add_node("plan", plan_node)
    builder.add_node("tool", tool_node)
    builder.add_edge(START, "plan")
    builder.add_conditional_edges("plan", route_after_plan, {"tool": "tool", END: END})
    builder.add_conditional_edges("tool", route_after_tool, {"plan": "plan", END: END})
    return builder.compile(checkpointer=checkpointer or MemorySaver())


def resume_hitl(graph: Any, thread_id: str, approved: bool, reason: str = "") -> dict[str, Any]:
    """Resume a paused LangGraph HITL interrupt() with explicit operator approval/rejection."""
    return graph.invoke(
        Command(resume={"approved": approved, "reason": reason}),
        config={"configurable": {"thread_id": thread_id}},
    )
