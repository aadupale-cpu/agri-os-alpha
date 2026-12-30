"""Multi-provider offline-first OpenAI-compatible LLM Router (SPEC.md Section 4)."""

from __future__ import annotations

import asyncio
import copy
import json
import os
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_CONFIG_PATH = REPO_ROOT / "config" / "llm_router.yaml"
EXAMPLE_CONFIG_PATH = REPO_ROOT / "config" / "llm_router.yaml.example"

GROQ_FORBIDDEN_TOP_KEYS = ("logprobs", "logit_bias", "top_logprobs")
TRANSIENT_STATUS_CODES = {429, 502, 503, 504}


class LLMRouterError(RuntimeError):
    """Raised when all candidate LLM providers fail or a request violates provider rules."""


@dataclass
class ProviderSpec:
    provider_id: str
    base_url: str
    model: str
    auth_env: str | None = None
    ollama_fallback_url: str | None = None
    supports_json_schema: bool = True
    supports_tools: bool = True
    zero_dollar_budget: bool = False
    headers: dict[str, str] = field(default_factory=dict)


def sanitize_request_for_provider(
    provider_id: str,
    payload: dict[str, Any],
    spec: ProviderSpec,
) -> tuple[dict[str, Any], dict[str, str]]:
    """Normalize OpenAI Chat Completions payload and headers per SPEC.md Section 4."""
    req = copy.deepcopy(payload)
    req.setdefault("model", spec.model)
    headers: dict[str, str] = {"Content-Type": "application/json", **spec.headers}

    if spec.auth_env:
        token = os.environ.get(spec.auth_env, "").strip()
        if token:
            headers["Authorization"] = f"Bearer {token}"

    if provider_id == "groq":
        for key in GROQ_FORBIDDEN_TOP_KEYS:
            req.pop(key, None)
        if "messages" in req and isinstance(req["messages"], list):
            for msg in req["messages"]:
                if isinstance(msg, dict):
                    msg.pop("name", None)
        req["n"] = 1
        rf = req.get("response_format")
        if isinstance(rf, dict) and rf.get("type") == "json_schema" and isinstance(rf.get("json_schema"), dict):
            rf["json_schema"].setdefault("strict", True)

    elif provider_id == "google_gemini":
        model_id = str(req.get("model", ""))
        if req.get("reasoning_effort") == "minimal" and "gemini-4" in model_id.lower():
            req.pop("reasoning_effort", None)

    elif provider_id == "openrouter":
        model_id = str(req.get("model", ""))
        if "/" not in model_id:
            raise LLMRouterError(
                f"OpenRouter requires org-prefixed model slug 'author/model[:free]', got '{model_id}'"
            )
        extra_body = req.get("extra_body")
        if spec.zero_dollar_budget and isinstance(extra_body, dict) and isinstance(extra_body.get("models"), list):
            non_free = [m for m in extra_body["models"] if not str(m).endswith(":free")]
            if non_free:
                raise LLMRouterError(
                    f"OpenRouter zero-dollar budget forbids mixing paid models {non_free} with :free models"
                )

    return req, headers


def normalize_provider_response(provider_id: str, data: dict[str, Any]) -> dict[str, Any]:
    """Normalize provider response quirks (e.g., Gemini missing streaming tool_calls[].index)."""
    out = copy.deepcopy(data)
    if provider_id == "google_gemini":
        for choice in out.get("choices", []):
            for container_key in ("delta", "message"):
                container = choice.get(container_key)
                if isinstance(container, dict) and isinstance(container.get("tool_calls"), list):
                    for tc in container["tool_calls"]:
                        if isinstance(tc, dict) and "index" not in tc:
                            tc["index"] = 0
    return out


def parse_sse_lines(lines: list[str], provider_id: str = "openrouter") -> list[dict[str, Any]]:
    """Parse SSE stream lines, ignoring OpenRouter SSE comment frames (': ...') and [DONE]."""
    events: list[dict[str, Any]] = []
    for raw_line in lines:
        line = raw_line.strip()
        if not line or line.startswith(":"):
            # Explicitly ignore SSE comment heartbeats (e.g., ': OPENROUTER PROCESSING')
            continue
        if line.startswith("data:"):
            body = line[5:].strip()
            if body == "[DONE]":
                break
            parsed = json.loads(body)
            events.append(normalize_provider_response(provider_id, parsed))
    return events


class MultiProviderLLMRouter:
    """Offline-first router supporting local_llama, nvidia_nim, groq, google_gemini, openrouter."""

    def __init__(
        self,
        config_path: Path | str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        cfg_file = Path(config_path) if config_path else (
            DEFAULT_CONFIG_PATH if DEFAULT_CONFIG_PATH.is_file() else EXAMPLE_CONFIG_PATH
        )
        raw_cfg = yaml.safe_load(cfg_file.read_text(encoding="utf-8"))
        self.default_profile: str = raw_cfg.get("default_profile", "offline_private")
        conc = raw_cfg.get("concurrency", {})
        max_streams = int(conc.get("max_local_streams", 1))
        self.max_local_streams: int = max(1, min(2, max_streams))
        self.connect_timeout_sec: float = float(conc.get("connect_timeout_sec", 15.0))
        self.cooldown_sec: float = float(conc.get("cooldown_sec", 60.0))

        self.providers: dict[str, ProviderSpec] = {}
        for pid, pdata in raw_cfg.get("providers", {}).items():
            self.providers[pid] = ProviderSpec(
                provider_id=pid,
                base_url=str(pdata["base_url"]).rstrip("/"),
                model=str(pdata["model"]),
                auth_env=pdata.get("auth_env"),
                ollama_fallback_url=(
                    str(pdata["ollama_fallback_url"]).rstrip("/")
                    if pdata.get("ollama_fallback_url")
                    else None
                ),
                supports_json_schema=bool(pdata.get("supports_json_schema", True)),
                supports_tools=bool(pdata.get("supports_tools", True)),
                zero_dollar_budget=bool(pdata.get("zero_dollar_budget", False)),
                headers=dict(pdata.get("headers") or {}),
            )

        self.profiles: dict[str, dict[str, Any]] = raw_cfg.get("profiles", {})
        self._cooldowns: dict[str, float] = {}
        self._local_semaphore = asyncio.Semaphore(self.max_local_streams)
        self._transport = transport
        self._clock = clock or time.monotonic

    def is_on_cooldown(self, provider_id: str) -> bool:
        until = self._cooldowns.get(provider_id, 0.0)
        return self._clock() < until

    def mark_cooldown(self, provider_id: str) -> None:
        if provider_id != "local_llama":
            self._cooldowns[provider_id] = self._clock() + self.cooldown_sec

    def get_candidate_chain(self, profile: str | None = None, tier: str = "fast") -> list[str]:
        prof_name = profile or self.default_profile
        prof = self.profiles.get(prof_name)
        if not prof:
            raise LLMRouterError(f"Unknown routing profile '{prof_name}'")
        tiers = prof.get("tiers", {})
        chain = list(tiers.get(tier) or tiers.get("fast") or ["local_llama"])
        if not prof.get("allow_external_network", False):
            return ["local_llama"]
        # Ensure local_llama is always final fallback
        if "local_llama" not in chain:
            chain.append("local_llama")
        return chain

    async def chat_completions(
        self,
        messages: list[dict[str, Any]],
        *,
        profile: str | None = None,
        tier: str = "fast",
        extra_params: dict[str, Any] | None = None,
        tools: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Dispatch Chat Completions with sanitization, cooldown, and guaranteed local_llama fallback."""
        chain = self.get_candidate_chain(profile=profile, tier=tier)
        errors: list[str] = []

        for pid in chain:
            if pid != "local_llama" and self.is_on_cooldown(pid):
                errors.append(f"{pid}: skipped (cooldown)")
                continue

            spec = self.providers[pid]
            if pid != "local_llama" and spec.auth_env and not os.environ.get(spec.auth_env):
                # No API key configured -> skip cloud cleanly without crashing offline workflow
                errors.append(f"{pid}: skipped (missing {spec.auth_env})")
                continue

            base_payload: dict[str, Any] = {
                "model": spec.model,
                "messages": messages,
            }
            if extra_params:
                base_payload.update(extra_params)
            if tools and spec.supports_tools:
                base_payload["tools"] = tools

            req_body, headers = sanitize_request_for_provider(pid, base_payload, spec)

            try:
                if pid == "local_llama":
                    async with self._local_semaphore:
                        data = await self._post_chat(spec.base_url, req_body, headers, pid)
                else:
                    data = await self._post_chat(spec.base_url, req_body, headers, pid)

                normalized = normalize_provider_response(pid, data)
                normalized["_router_meta"] = {
                    "provider_id": pid,
                    "profile": profile or self.default_profile,
                    "tier": tier,
                    "failover_history": errors,
                }
                return normalized
            except (httpx.TimeoutException, httpx.ConnectError, httpx.NetworkError) as exc:
                self.mark_cooldown(pid)
                errors.append(f"{pid}: network/timeout ({exc.__class__.__name__})")
            except httpx.HTTPStatusError as exc:
                status = exc.response.status_code
                if status in TRANSIENT_STATUS_CODES or status >= 500:
                    self.mark_cooldown(pid)
                    errors.append(f"{pid}: HTTP {status}")
                else:
                    # 4xx client error (e.g. Groq 400): record and fail over safely
                    errors.append(f"{pid}: HTTP {status} ({exc.response.text[:160]})")

        raise LLMRouterError(f"All LLM providers failed: {'; '.join(errors)}")

    async def _post_chat(
        self,
        base_url: str,
        req_body: dict[str, Any],
        headers: dict[str, str],
        provider_id: str,
    ) -> dict[str, Any]:
        url = f"{base_url}/chat/completions"
        timeout = httpx.Timeout(connect=self.connect_timeout_sec, read=60.0, write=30.0, pool=15.0)
        async with httpx.AsyncClient(transport=self._transport, timeout=timeout) as client:
            resp = await client.post(url, json=req_body, headers=headers)
            resp.raise_for_status()
            content_type = resp.headers.get("content-type", "")
            if "text/event-stream" in content_type:
                events = parse_sse_lines(resp.text.splitlines(), provider_id=provider_id)
                return events[-1] if events else {"choices": []}
            return resp.json()
