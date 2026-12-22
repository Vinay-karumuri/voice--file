"""Input validation and schema normalization aligned with T2 Data Visit Log Fields."""

from __future__ import annotations

import re
from typing import Any

from app.services.client_matcher import match_client, match_products
from app.services.date_resolver import is_valid_iso_date, resolve_date_phrase

ALLOWED_MOODS = {"positive", "neutral", "at_risk", "unclear"}
ALLOWED_FOLLOW_UP_STATUS = {"pending", "completed", "dismissed"}
ALLOWED_CHANNELS = {"whatsapp", "email"}
ALLOWED_DRAFT_LANGUAGES = {"english", "telugu"}


def allowed_audio_file(filename: str, allowed_extensions: set[str]) -> bool:
    if not filename or "." not in filename:
        return False
    ext = filename.rsplit(".", 1)[1].lower()
    return ext in allowed_extensions


def truncate_to_two_sentences(text: str) -> str:
    """Enforce T2 Visit log field rule: 'two sentences at most'."""
    cleaned = re.sub(r"\s+", " ", (text or "").strip())
    if not cleaned:
        return ""
    parts = re.split(r"(?<=[.!?])\s+", cleaned)
    parts = [p.strip() for p in parts if p.strip()]
    return " ".join(parts[:2])


def normalize_mood(value: Any) -> str:
    raw = str(value or "").strip().lower().replace("-", "_").replace(" ", "_")
    mapping = {
        "happy": "positive",
        "satisfied": "positive",
        "good": "positive",
        "interested": "positive",
        "warm": "positive",
        "ok": "neutral",
        "okay": "neutral",
        "mixed": "neutral",
        "unhappy": "at_risk",
        "frustrated": "at_risk",
        "angry": "at_risk",
        "negative": "at_risk",
        "risk": "at_risk",
        "concerned": "at_risk",
        "atrisk": "at_risk",
        "unknown": "unclear",
        "n/a": "unclear",
        "": "unclear",
    }
    raw = mapping.get(raw, raw)
    return raw if raw in ALLOWED_MOODS else "unclear"


def normalize_str_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        items = re.split(r"[;\n|]+", value)
        return [i.strip() for i in items if i.strip()]
    if isinstance(value, list):
        return [str(i).strip() for i in value if i is not None and str(i).strip()]
    return [str(value).strip()] if str(value).strip() else []


def normalize_extracted_visit(
    raw_visit: dict[str, Any],
    clients: list[dict[str, Any]],
    master_products: list[str],
    reference_date: str,
    full_transcript: str = "",
) -> dict[str, Any]:
    """Validate, resolve dates, match client & products, and normalize one extracted visit."""
    mentioned = str(raw_visit.get("customer_name") or raw_visit.get("client_name") or raw_visit.get("raw_mentioned_name") or "").strip()
    explicit_id = str(raw_visit.get("client_id") or "").strip()
    summary = truncate_to_two_sentences(str(raw_visit.get("summary") or raw_visit.get("visit_summary") or ""))
    requirements = normalize_str_list(raw_visit.get("requirements"))
    concerns = normalize_str_list(raw_visit.get("concerns"))
    next_action = str(raw_visit.get("next_action") or "").strip()
    mood = normalize_mood(raw_visit.get("mood") or raw_visit.get("customer_mood"))
    raw_follow_up = str(raw_visit.get("follow_up_date") or raw_visit.get("follow_up_phrase") or "").strip()
    raw_visit_date = str(raw_visit.get("visit_date") or "").strip()
    visit_excerpt = str(raw_visit.get("transcript_excerpt") or "").strip()

    # Visit date defaults to reference date unless explicitly stated & valid
    resolved_visit_date = resolve_date_phrase(raw_visit_date, reference_date) if raw_visit_date else reference_date
    if not resolved_visit_date or not is_valid_iso_date(resolved_visit_date):
        resolved_visit_date = reference_date

    # Follow-up date strictly blank if not mentioned or unresolvable
    resolved_follow_up = resolve_date_phrase(raw_follow_up, reference_date) if raw_follow_up else ""

    # Context text for smart city/area/company disambiguation (prefer excerpt when multi-customer)
    context_text = " ".join(x for x in [
        mentioned,
        visit_excerpt,
        summary,
        " ".join(requirements),
        " ".join(concerns),
        raw_visit.get("location_hint", ""),
    ] if x)
    # Only fall back to full transcript if no excerpt was provided
    if not visit_excerpt and full_transcript:
        context_text = f"{context_text} {full_transcript}"

    # Run deterministic client matcher against the real master dataset
    match_query = mentioned or (explicit_id if explicit_id.upper().startswith("CL") else "")
    match_result = match_client(match_query, clients, context_text=context_text)

    # If the LLM supplied a valid CL### ID directly AND deterministic matcher agrees on candidates, respect unambiguous match
    if match_result["match_status"] != "matched" and explicit_id.upper().startswith("CL"):
        cand_ids = {c["client_id"].upper() for c in match_result["candidates"]}
        if explicit_id.upper() in cand_ids and not match_result["is_ambiguous"]:
            client_obj = next((c for c in clients if c["client_id"].upper() == explicit_id.upper()), None)
            if client_obj:
                match_result.update({
                    "match_status": "matched",
                    "client_id": client_obj["client_id"],
                    "client_name": client_obj["company"],
                    "matched_client": client_obj,
                    "is_ambiguous": False,
                })

    # Identify mentioned catalog products
    product_text_pool = requirements + concerns + [summary, visit_excerpt, next_action]
    explicit_products = normalize_str_list(raw_visit.get("products_mentioned"))
    matched_products = match_products(explicit_products + product_text_pool, master_products)

    return {
        "client_id": match_result["client_id"],
        "client_name": match_result["client_name"],
        "raw_mentioned_name": mentioned,
        "match_status": match_result["match_status"],
        "match_confidence": match_result["confidence"],
        "match_reason": match_result["match_reason"],
        "is_ambiguous": match_result["is_ambiguous"],
        "match_candidates": match_result["candidates"],
        "matched_client": match_result["matched_client"],
        "visit_date": resolved_visit_date,
        "summary": summary,
        "requirements": requirements,
        "concerns": concerns,
        "matched_products": matched_products,
        "next_action": next_action,
        "follow_up_date": resolved_follow_up,
        "follow_up_phrase": raw_follow_up,
        "mood": mood,
        "transcript": visit_excerpt or full_transcript,
    }


def validate_visit_payload(payload: dict[str, Any]) -> tuple[dict[str, Any] | None, str | None]:
    if not isinstance(payload, dict):
        return None, "Request body must be a JSON object."

    client_id = str(payload.get("client_id") or "NEW").strip()
    if not client_id:
        client_id = "NEW"
    client_name = str(payload.get("client_name") or "").strip()
    if not client_name:
        return None, "client_name is required."

    visit_date = str(payload.get("visit_date") or "").strip()
    if not visit_date or not is_valid_iso_date(visit_date):
        return None, "visit_date must be a valid YYYY-MM-DD date."

    follow_up_date = str(payload.get("follow_up_date") or "").strip()
    if follow_up_date and not is_valid_iso_date(follow_up_date):
        return None, "follow_up_date must be empty or a valid YYYY-MM-DD date."

    follow_up_status = str(payload.get("follow_up_status") or "pending").strip().lower()
    if follow_up_status not in ALLOWED_FOLLOW_UP_STATUS:
        return None, f"follow_up_status must be one of {sorted(ALLOWED_FOLLOW_UP_STATUS)}."

    mood = normalize_mood(payload.get("mood"))
    summary = truncate_to_two_sentences(str(payload.get("summary") or ""))

    return {
        "audio_file_id": payload.get("audio_file_id"),
        "client_id": client_id,
        "client_name": client_name,
        "raw_mentioned_name": str(payload.get("raw_mentioned_name") or client_name).strip(),
        "match_status": str(payload.get("match_status") or ("matched" if client_id.upper().startswith("CL") else "unmatched")).strip().lower(),
        "match_confidence": payload.get("match_confidence"),
        "match_reason": str(payload.get("match_reason") or "").strip(),
        "match_candidates": payload.get("match_candidates") if isinstance(payload.get("match_candidates"), list) else [],
        "visit_date": visit_date,
        "summary": summary,
        "requirements": normalize_str_list(payload.get("requirements")),
        "concerns": normalize_str_list(payload.get("concerns")),
        "matched_products": normalize_str_list(payload.get("matched_products")),
        "next_action": str(payload.get("next_action") or "").strip(),
        "follow_up_date": follow_up_date,
        "follow_up_status": follow_up_status,
        "mood": mood,
        "transcript": str(payload.get("transcript") or "").strip(),
        "source_language": str(payload.get("source_language") or "").strip(),
        "is_ambiguous": 1 if payload.get("is_ambiguous") else 0,
        "notes": str(payload.get("notes") or "").strip(),
    }, None
