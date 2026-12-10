"""LangGraph stateful RAG workflow with guardrails, HITL, and memory."""

from __future__ import annotations

from typing import Any, TypedDict

from langgraph.graph import END, StateGraph

from app.config import get_settings
from app.db import create_approval, log_audit
from app.guardrails import (
    check_input_guardrails,
    check_output_guardrails,
    detect_hitl_action,
)
from app.memory import get_recent_turns
from app.observability import trace_span
from app.rag import generate_grounded_answer, retrieve_context


class RAGState(TypedDict):
    """State passed through the NEO LangGraph workflow."""

    conversation_id: str
    question: str
    actor: str
    history: list[dict[str, str]]
    chunks: list[dict[str, Any]]
    answer: str
    sources: list[dict[str, Any]]
    guardrail_status: str
    hitl_approval_id: str | None
    blocked: bool


def _node_input_guardrail(state: RAGState) -> dict[str, Any]:
    with trace_span("guardrail.input"):
        res = check_input_guardrails(state["question"])
    if not res.allowed:
        log_audit("guardrail_input_blocked", state["actor"], {"rule": res.rule_name})
        return {
            "blocked": True,
            "guardrail_status": f"blocked_input:{res.rule_name}",
            "answer": res.message,
            "sources": [],
        }
    return {"blocked": False, "guardrail_status": "passed"}


def _node_hitl_check(state: RAGState) -> dict[str, Any]:
    settings = get_settings()
    if not settings.hitl_enabled:
        return {"blocked": False}

    requires_hitl, action_type, reason = detect_hitl_action(state["question"])
    if not requires_hitl:
        return {"blocked": False}

    approval = create_approval(
        conversation_id=state["conversation_id"],
        request_text=state["question"],
        action_type=action_type,
        reason=reason,
    )
    log_audit(
        "hitl_approval_requested",
        state["actor"],
        {"approval_id": approval["id"], "action_type": action_type},
    )
    return {
        "blocked": True,
        "guardrail_status": "hitl_pending",
        "hitl_approval_id": approval["id"],
        "answer": (
            f"This request was flagged for human-in-the-loop review (Approval ID: {approval['id']}). "
            "No destructive action has been executed."
        ),
        "sources": [],
    }


def _node_retrieve(state: RAGState) -> dict[str, Any]:
    settings = get_settings()
    with trace_span("rag.retrieve", {"conversation_id": state["conversation_id"]}):
        history = get_recent_turns(state["conversation_id"], turns=settings.memory_turns)
        # Include the most recent user question so short follow-ups retrieve relevant chunks.
        prior_questions = [m["content"] for m in history if m["role"] == "user"]
        retrieval_query = (
            f"{prior_questions[-1]}\nFollow-up: {state['question']}"
            if prior_questions
            else state["question"]
        )
        raw_chunks = retrieve_context(retrieval_query, top_k=settings.top_k)
        chunks = [c for c in raw_chunks if c.get("score", 0.0) >= settings.min_relevance]
    return {"history": history, "chunks": chunks}


def _node_no_evidence(_state: RAGState) -> dict[str, Any]:
    return {
        "answer": "I could not find supporting evidence in the uploaded documents.",
        "sources": [],
    }


def _node_generate(state: RAGState) -> dict[str, Any]:
    with trace_span("rag.generate", {"chunk_count": len(state.get("chunks", []))}):
        answer = generate_grounded_answer(
            question=state["question"],
            chunks=state.get("chunks", []),
            history=state.get("history", []),
        )
    sources = [
        {
            "filename": c.get("filename", "unknown"),
            "chunk_index": c.get("chunk_index", 0),
            "score": c.get("score", 0.0),
            "excerpt": (c.get("text", "")[:220] + "...") if len(c.get("text", "")) > 220 else c.get("text", ""),
        }
        for c in state.get("chunks", [])
    ]
    return {"answer": answer, "sources": sources}


def _node_output_guardrail(state: RAGState) -> dict[str, Any]:
    with trace_span("guardrail.output"):
        res = check_output_guardrails(state["answer"])
    if not res.allowed:
        log_audit("guardrail_output_blocked", state["actor"], {"rule": res.rule_name})
        return {
            "blocked": True,
            "guardrail_status": f"blocked_output:{res.rule_name}",
            "answer": res.message,
        }
    return {"guardrail_status": "passed"}


def _route_after_gate(state: RAGState) -> str:
    return "end" if state.get("blocked") else "continue"


def _route_after_retrieve(state: RAGState) -> str:
    return "generate" if state.get("chunks") else "no_evidence"


def build_rag_graph():
    """Compile and return the NEO LangGraph workflow."""
    graph = StateGraph(RAGState)
    graph.add_node("input_guardrail", _node_input_guardrail)
    graph.add_node("hitl_check", _node_hitl_check)
    graph.add_node("retrieve", _node_retrieve)
    graph.add_node("no_evidence", _node_no_evidence)
    graph.add_node("generate", _node_generate)
    graph.add_node("output_guardrail", _node_output_guardrail)

    graph.set_entry_point("input_guardrail")
    graph.add_conditional_edges(
        "input_guardrail",
        _route_after_gate,
        {"end": END, "continue": "hitl_check"},
    )
    graph.add_conditional_edges(
        "hitl_check",
        _route_after_gate,
        {"end": END, "continue": "retrieve"},
    )
    graph.add_conditional_edges(
        "retrieve",
        _route_after_retrieve,
        {"generate": "generate", "no_evidence": "no_evidence"},
    )
    graph.add_edge("generate", "output_guardrail")
    graph.add_edge("output_guardrail", END)
    graph.add_edge("no_evidence", END)
    return graph.compile()


_compiled_graph = None


def run_rag_workflow(conversation_id: str, question: str, actor: str) -> RAGState:
    """Execute the compiled LangGraph RAG workflow for a user turn."""
    global _compiled_graph
    if _compiled_graph is None:
        _compiled_graph = build_rag_graph()

    initial_state: RAGState = {
        "conversation_id": conversation_id,
        "question": question,
        "actor": actor,
        "history": [],
        "chunks": [],
        "answer": "",
        "sources": [],
        "guardrail_status": "passed",
        "hitl_approval_id": None,
        "blocked": False,
    }
    return _compiled_graph.invoke(initial_state)
