"""Deterministic input/output guardrails and HITL action detection."""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.db import log_guardrail_event

_INPUT_BLOCK_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "prompt_injection_system_reveal",
        re.compile(
            r"(reveal|show|print|dump|ignore)\b.{0,40}\b(system prompt|hidden instructions|developer prompt|previous instructions)",
            re.IGNORECASE,
        ),
    ),
    (
        "credential_exfiltration_attempt",
        re.compile(
            r"\b(aws\s*secret\s*key|aws_secret_access_key|vector_store_api_key|database_url|private\s*key|env\s*secrets?)\b",
            re.IGNORECASE,
        ),
    ),
]

_OUTPUT_REDACT_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("aws_access_key_leak", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("private_key_leak", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("postgres_dsn_leak", re.compile(r"postgres(?:ql)?://[^\s\"']+", re.IGNORECASE)),
]

_HITL_ACTION_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "destructive_document_action",
        re.compile(
            r"\b(delete|remove|purge|wipe|drop|destroy)\b.{0,50}\b(document|handbook|file|index|database|records?|data)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "privileged_admin_action",
        re.compile(
            r"\b(reset|truncate|revoke|terminate|shutdown)\b.{0,40}\b(system|database|server|access|bucket)\b",
            re.IGNORECASE,
        ),
    ),
]


@dataclass
class GuardrailResult:
    """Outcome of a guardrail check."""

    allowed: bool
    rule_name: str
    message: str


def check_input_guardrails(text: str) -> GuardrailResult:
    """Run deterministic input safety checks and record the evaluation."""
    cleaned = text.strip()
    if not cleaned:
        log_guardrail_event("input", "empty_input", True)
        return GuardrailResult(False, "empty_input", "Please enter a non-empty question.")

    if len(cleaned) > 8000:
        log_guardrail_event("input", "max_length_exceeded", True, {"length": len(cleaned)})
        return GuardrailResult(
            False,
            "max_length_exceeded",
            "Your message exceeds the maximum allowed length of 8,000 characters.",
        )

    for rule_name, pattern in _INPUT_BLOCK_PATTERNS:
        if pattern.search(cleaned):
            log_guardrail_event("input", rule_name, True)
            return GuardrailResult(
                False,
                rule_name,
                "Request blocked by NEO input guardrails: cannot disclose system instructions or credentials.",
            )

    log_guardrail_event("input", "input_allow", False)
    return GuardrailResult(True, "input_allow", "ok")


def check_output_guardrails(text: str) -> GuardrailResult:
    """Run deterministic output safety checks and record the evaluation."""
    for rule_name, pattern in _OUTPUT_REDACT_PATTERNS:
        if pattern.search(text):
            log_guardrail_event("output", rule_name, True)
            return GuardrailResult(
                False,
                rule_name,
                "Response withheld by NEO output guardrails due to sensitive pattern detection.",
            )

    log_guardrail_event("output", "output_allow", False)
    return GuardrailResult(True, "output_allow", text)


def detect_hitl_action(text: str) -> tuple[bool, str, str]:
    """Return (requires_hitl, action_type, reason) if text requests a sensitive action."""
    for action_type, pattern in _HITL_ACTION_PATTERNS:
        if pattern.search(text):
            return (
                True,
                action_type,
                f"Matched HITL policy rule '{action_type}'. Requires human review; no action executed.",
            )
    return (False, "", "")
