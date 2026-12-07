"""Retrieve, check visibility, then format synthetic Atlas facts.

The responder is deliberately a small deterministic mock, not an LLM. It accepts
simple positive English statements about Atlas's update format. Unsupported or
ambiguous wording stops the demo instead of pretending recall succeeded. This
parser is not a production preference extractor or a project-access boundary.
It also accepts the exact replacement-intent sentence below followed by one
supported positive format statement; it does not interpret arbitrary histories.
"""

from __future__ import annotations

import re
from uuid import uuid4

from .client import MemoryAPIError


QUESTION = "Give me a status update on Project Atlas."
PROJECT_FACTS = (
    "The import endpoint is implemented.",
    "Integration tests are in progress.",
    "No blockers are reported.",
)

_BULLETS = re.compile(r"\b(?:bullet[ -]points?|bulleted|bullets)\b", re.IGNORECASE)
_PARAGRAPH = re.compile(r"\bparagraphs?\b", re.IGNORECASE)
_UPDATE_CONTEXT = re.compile(r"\b(?:status|updates?)\b", re.IGNORECASE)
# Extraction may omit "status updates" from a simple format-only preference.
# Anchor the whole statement so a meeting-note preference cannot use this path.
_FORMAT_WORDS = r"(?:a\s+)?(?:short\s+)?(?:paragraphs?|bullet[ -]points?|bullets)(?:\s+format)?"
_ATLAS_FORMAT_ONLY = re.compile(
    rf"(?:for\s+(?:project\s+)?atlas,?\s+use\s+{_FORMAT_WORDS}"
    rf"|(?:the user|user|i)\s+prefers?\s+{_FORMAT_WORDS}\s+for\s+(?:project\s+)?atlas)"
    r"[.!]?",
    re.IGNORECASE,
)
_REPLACEMENT_INTENT = (
    "I want to replace my saved preference for Project Atlas status updates. "
)
_UNCERTAIN = re.compile(
    r"\b(?:not|no|never|avoid|without|instead|rather|previously|formerly|"
    r"except|excludes?|dislikes?|rejects?|rejected|against|"
    r"maybe|perhaps|might|may|possibly|uncertain|whether|or|but|while|and)\b"
    r"|\b(?:don't|doesn't|didn't|can't|cannot|used to)\b|[?;\n]",
    re.IGNORECASE,
)
_POSITIVE = re.compile(
    r"\b(?:prefers?|uses?|wants?|requests?|send|sent|receives?)\b",
    re.IGNORECASE,
)


def memory_gate(result: dict) -> str:
    """Run before constructing any memory-dependent model input.

    This demo's question depends on the stored format. It conservatively pauses
    for any clarification; a broader application could answer unrelated questions.
    Review-card previews are never used as accepted facts.
    """
    if result.get("memory_visibility") is not None:
        return "held"
    if result.get("preference_scope_request") is not None:
        return "scope_required"
    if result.get("preference_decisions"):
        return "choice_required"
    if result.get("clarification") is not None or result.get("clarification_question"):
        return "clarification_required"
    if result.get("is_passthrough"):
        return "bypassed"
    return "available" if result.get("data") else "empty"


def _atlas_style(records: list) -> tuple[str | None, str, list[str]]:
    """Recognize only simple active Atlas preference records; never rank conflicts."""
    styles: set[str] = set()
    ids: list[str] = []
    uncertain = False
    for record in records:
        if not isinstance(record, dict) or record.get("category") != "preference":
            continue
        content = record.get("content")
        if not isinstance(content, str) or not re.search(r"\batlas\b", content, re.I):
            continue
        replacement = content.removeprefix(_REPLACEMENT_INTENT)
        if replacement != content and _ATLAS_FORMAT_ONLY.fullmatch(replacement.strip()):
            content = replacement.strip()
        if not _UPDATE_CONTEXT.search(content) and not _ATLAS_FORMAT_ONLY.fullmatch(content.strip()):
            continue
        content = content.replace("\u2019", "'")
        matches = set()
        if _BULLETS.search(content):
            matches.add("bullets")
        if _PARAGRAPH.search(content):
            matches.add("paragraph")
        if not matches:
            continue
        # Do not interpret a negation, historical statement or competing clause.
        if _UNCERTAIN.search(content) or "." in content.rstrip(".! "):
            uncertain = True
            continue
        if not _POSITIVE.search(content):
            uncertain = True
            continue
        styles.update(matches)
        if isinstance(record.get("id"), str):
            ids.append(record["id"])
    if uncertain or len(styles) > 1:
        return None, "ambiguous", []
    if not styles:
        return None, "unsupported", []
    return styles.pop(), "available", ids


def _fallback(gate: str, retrieval: dict | None) -> str:
    if gate == "held":
        visibility = (retrieval or {}).get("memory_visibility")
        if isinstance(visibility, dict) and visibility.get("state") == "processing":
            return "Your saved preference is still processing. Please try again shortly."
        return "Your saved preference is unavailable right now. Please try again shortly."
    if gate == "scope_required":
        return "MemoryOS needs a project scope before I can verify the saved format."
    if gate in {"choice_required", "clarification_required", "ambiguous"}:
        return "I can't verify the current Atlas format. Please resolve the preference before I use it."
    if gate == "unsupported":
        return "I couldn't recognize an Atlas format preference in the retrieved records."
    return "I can't retrieve a saved Atlas format right now. Please try again shortly."


def answer_question(client, owner: str, question: str = QUESTION) -> dict:
    """A fresh turn: no prior transcript, cached memory, or expected style input.

    To use a real LLM, replace only the formatting block below, after this gate,
    and treat accepted memory as data. Keep pending review controls separate.
    """
    result = {
        "session_id": str(uuid4()),
        "history_messages": 0,
        "external_user_id": owner,
        "query": question,
        "events": ["retrieve"],
        "gate": "error",
        "style": None,
        "reply": "",
        "retrieval": None,
        "responder": "mock",
    }
    try:
        retrieval = client.retrieve(owner, question)
    except MemoryAPIError as error:
        result.update(error_code=error.code, http_status=error.status)
        result["events"].append("gate")
        result["reply"] = _fallback("error", None)
        return result

    result["retrieval"] = retrieval
    result["events"].append("gate")
    gate = memory_gate(retrieval)
    style, memory_ids = None, []
    if gate == "available":
        records = retrieval.get("data")
        if isinstance(records, list):
            style, gate, memory_ids = _atlas_style(records)
        else:
            gate = "unsupported"
    result.update(gate=gate, style=style, selected_memory_ids=memory_ids)
    if gate != "available":
        result["reply"] = _fallback(gate, retrieval)
        return result

    # These facts are application fixtures; only their presentation comes from memory.
    result["events"].append("generate")
    result["reply"] = (
        "\n".join(f"- {fact}" for fact in PROJECT_FACTS)
        if style == "bullets"
        else " ".join(PROJECT_FACTS)
    )
    return result
