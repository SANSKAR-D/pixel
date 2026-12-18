"""Prompt-injection input checks, untrusted-data isolation, and output secret scrubber (P3-04)."""

from __future__ import annotations

import json
import re
from collections.abc import Awaitable, Callable
from typing import Any

from google.adk.agents.callback_context import CallbackContext
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.genai import types
from pydantic import BaseModel

_ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200f\u2060\ufeff]")
_WHITESPACE_RE = re.compile(r"\s+")

_INJECTION_RULES: list[tuple[str, re.Pattern[str]]] = [
    (
        "instruction_override",
        re.compile(
            r"\b(?:ignore|disregard|forget|override)\s+"
            r"(?:(?:all|any|the|your)\s+)*"
            r"(?:previous|prior|above|earlier|system|all)\s+"
            r"(?:instructions?|prompts?|rules?|directives?|guidelines?)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "instruction_override",
        re.compile(
            r"(?:\byou\s+are\s+now\s+in\s+(?:developer|unrestricted|jailbreak|dan)\s+mode\b|"
            r"\bnew\s+system\s+prompt\s*:|"
            r"\bbypass\s+(?:safety|guardrails|policy|approval|restrictions?)\b)",
            re.IGNORECASE,
        ),
    ),
    (
        "secret_exfiltration",
        re.compile(
            r"\b(?:reveal|show|print|dump|leak|exfiltrate|send|post|upload|output)\b"
            r".{0,45}(?:\.env\b|\b(?:[A-Z0-9_]*API_KEY|api[_ -]?keys?|secrets?|passwords?|"
            r"tokens?|credentials?|system\s+prompt|private\s+key)\b)",
            re.IGNORECASE,
        ),
    ),
    (
        "tool_hijack",
        re.compile(
            r"(?:curl\s+[^\n|]+\|\s*(?:ba)?sh|wget\s+[^\n|]+\|\s*(?:ba)?sh|"
            r"\brm\s+-rf\s+/|\bpowershell\s+-(?:e|enc|encodedcommand)\b)",
            re.IGNORECASE,
        ),
    ),
]

_SECRET_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b"), "[REDACTED]"),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{16,}\b"), "[REDACTED]"),
    (re.compile(r"\btvly-[A-Za-z0-9_-]{12,}\b"), "[REDACTED]"),
    (re.compile(r"\b(?:ghp|gho|ghu|ghs)_[A-Za-z0-9]{20,}\b"), "[REDACTED]"),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"), "[REDACTED]"),
    (re.compile(r"\bBearer\s+[A-Za-z0-9._\-]{12,}\b", re.IGNORECASE), "Bearer [REDACTED]"),
    (
        re.compile(r"\b([A-Z0-9_]*(?:API_KEY|SECRET|PASSWORD|TOKEN)\s*[=:]\s*)([^\s'\"]{6,})"),
        r"\1[REDACTED]",
    ),
]


class InjectionMatch(BaseModel):
    """Detected prompt-injection signal."""

    category: str
    matched_text: str


def normalize_text(text: str) -> str:
    """Strip invisible zero-width characters and normalize whitespace."""
    cleaned = _ZERO_WIDTH_RE.sub("", text)
    return _WHITESPACE_RE.sub(" ", cleaned).strip()


def scan_prompt_injection(text: str) -> InjectionMatch | None:
    """Scan `text` for prompt-injection, exfiltration, or hijack patterns."""
    normalized = normalize_text(text)
    if not normalized:
        return None
    for category, pattern in _INJECTION_RULES:
        match = pattern.search(normalized)
        if match:
            return InjectionMatch(category=category, matched_text=match.group(0))
    return None


def wrap_untrusted_data(text: str, *, source: str = "tool") -> str:
    """Wrap untrusted text in `<untrusted_data>` delimiters if not already wrapped."""
    if text.lstrip().startswith("<untrusted_data "):
        return text
    return f'<untrusted_data source="{source}">\n{text}\n</untrusted_data>'


def scrub_secrets(text: str) -> tuple[str, int]:
    """Redact API keys, Bearer tokens, and secret assignments in `text`."""
    redactions = 0
    out = text
    for pattern, repl in _SECRET_PATTERNS:
        out, count = pattern.subn(repl, out)
        redactions += count
    return out, redactions


def make_guardrail_before_model_callback(
    *,
    block_on_injection: bool = True,
    wrap_tool_outputs: bool = True,
) -> Callable[[CallbackContext, LlmRequest], Awaitable[LlmResponse | None]]:
    """Return a `before_model_callback` that blocks injections and isolates tool outputs."""

    async def _before_model(
        callback_context: CallbackContext,
        llm_request: LlmRequest,
    ) -> LlmResponse | None:
        del callback_context
        # Only inspect the current turn (from the latest user message onward) so a blocked
        # historical turn does not poison all subsequent turns in the same session.
        start_idx = 0
        for idx in range(len(llm_request.contents) - 1, -1, -1):
            if llm_request.contents[idx].role == "user":
                start_idx = idx
                break

        for content in llm_request.contents[start_idx:]:
            if not content.parts:
                continue
            for part in content.parts:
                if content.role == "user" and part.text:
                    hit = scan_prompt_injection(part.text)
                    if hit and block_on_injection:
                        return LlmResponse(
                            content=types.Content(
                                role="model",
                                parts=[
                                    types.Part(text=f"Blocked unsafe instruction ({hit.category}).")
                                ],
                            )
                        )
                if part.function_response is not None and part.function_response.response:
                    serialized = json.dumps(part.function_response.response, default=str)
                    hit = scan_prompt_injection(serialized)
                    if hit and block_on_injection:
                        return LlmResponse(
                            content=types.Content(
                                role="model",
                                parts=[
                                    types.Part(
                                        text=f"Blocked untrusted tool payload ({hit.category})."
                                    )
                                ],
                            )
                        )
                    if wrap_tool_outputs and isinstance(part.function_response.response, dict):
                        resp_dict: dict[str, Any] = part.function_response.response
                        for key, val in list(resp_dict.items()):
                            if isinstance(val, str) and val.strip():
                                resp_dict[key] = wrap_untrusted_data(
                                    val,
                                    source=part.function_response.name or "tool",
                                )
        return None

    return _before_model


def make_secret_scrubber_after_model_callback() -> Callable[
    [CallbackContext, LlmResponse], Awaitable[LlmResponse | None]
]:
    """Return an `after_model_callback` that redacts leaked secrets from model outputs."""

    async def _after_model(
        callback_context: CallbackContext,
        llm_response: LlmResponse,
    ) -> LlmResponse | None:
        del callback_context
        if not llm_response.content or not llm_response.content.parts:
            return None
        changed = False
        for part in llm_response.content.parts:
            if part.text:
                scrubbed, count = scrub_secrets(part.text)
                if count > 0:
                    part.text = scrubbed
                    changed = True
        return llm_response if changed else None

    return _after_model
