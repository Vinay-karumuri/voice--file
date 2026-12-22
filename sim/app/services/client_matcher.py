"""Customer matching engine against T2 Data client list.

Handles:
- Exact client_id, company, contact_person, and called_as matches.
- Informal Indian honorifics & nicknames (garu, ji, bhai, bhau, anna, madam, sir, saab, paaji).
- City/area/company context disambiguation.
- Explicit ambiguity detection (e.g., "Sharma" -> CL001 & CL002; "Srinivas" -> CL003 & CL023).
- Safe NEW / UNMATCHED classification without inventing records.
"""

from __future__ import annotations

import re
from difflib import SequenceMatcher
from typing import Any


HONORIFICS = {
    "ji", "garu", "bhai", "bhau", "anna", "madam", "maam", "sir", "saab", "sahab",
    "mr", "mrs", "ms", "dr", "shri", "sri", "paaji", "akka", "chelli",
}

GENERIC_BUSINESS_WORDS = {
    "constructions", "construction", "builders", "builder", "traders", "trader",
    "developers", "developer", "infra", "infrastructure", "cement", "depot",
    "hardware", "projects", "tiles", "gallery", "sons", "contractors", "contractor",
    "homes", "enterprises", "works", "sanitary", "pipes", "civil", "villas", "llp",
    "block", "industries", "paints", "housing", "society", "buildmart", "facility",
    "services", "steels", "steel", "landscapes", "interiors", "roofing", "and", "&",
    "co", "pvt", "ltd",
}


def _clean(text: str) -> str:
    if not text:
        return ""
    s = text.lower()
    s = re.sub(r"[^a-z0-9\s]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _strip_honorifics(text: str) -> str:
    tokens = [t for t in _clean(text).split() if t not in HONORIFICS]
    return " ".join(tokens)


def _core_tokens(text: str) -> set[str]:
    return {
        t for t in _clean(text).split()
        if len(t) >= 2 and t not in HONORIFICS and t not in GENERIC_BUSINESS_WORDS
    }


def _sim(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, a, b).ratio()


def match_client(
    query: str,
    clients: list[dict[str, Any]],
    context_text: str = "",
) -> dict[str, Any]:
    """Match a spoken/extracted customer name against the master client list.

    Returns:
        {
            "match_status": "matched" | "ambiguous" | "unmatched",
            "client_id": "CL###" | "NEW",
            "client_name": str,
            "matched_client": dict | None,
            "confidence": float,
            "is_ambiguous": bool,
            "match_reason": str,
            "candidates": list[dict],  # ranked top matches with score & reason
        }
    """
    raw_query = (query or "").strip()
    if not raw_query:
        return {
            "match_status": "unmatched",
            "client_id": "NEW",
            "client_name": "",
            "matched_client": None,
            "confidence": 0.0,
            "is_ambiguous": False,
            "match_reason": "No customer name mentioned.",
            "candidates": [],
        }

    q_clean = _clean(raw_query)
    q_no_hon = _strip_honorifics(raw_query)
    q_core = _core_tokens(raw_query)
    ctx_clean = _clean(context_text)

    # 1. Direct client_id lookup
    cid_match = re.fullmatch(r"cl\s*0*(\d{1,3})", q_clean)
    if cid_match:
        target_num = int(cid_match.group(1))
        for c in clients:
            c_num_m = re.fullmatch(r"CL0*(\d+)", c.get("client_id", ""))
            if c_num_m and int(c_num_m.group(1)) == target_num:
                return {
                    "match_status": "matched",
                    "client_id": c["client_id"],
                    "client_name": c["company"],
                    "matched_client": c,
                    "confidence": 1.0,
                    "is_ambiguous": False,
                    "match_reason": f"Exact client ID match ({c['client_id']}).",
                    "candidates": [{
                        "client_id": c["client_id"],
                        "company": c["company"],
                        "contact_person": c["contact_person"],
                        "called_as": c["called_as"],
                        "city": c["city"],
                        "area": c["area"],
                        "score": 1.0,
                        "reason": "Exact client_id match",
                    }],
                }

    scored: list[tuple[float, dict[str, Any], str]] = []

    for c in clients:
        company = c.get("company", "")
        contact = c.get("contact_person", "")
        called_as = c.get("called_as", "")
        city = c.get("city", "")
        area = c.get("area", "")

        comp_c = _clean(company)
        cont_c = _clean(contact)
        call_c = _clean(called_as)
        call_no_hon = _strip_honorifics(called_as)
        cont_no_hon = _strip_honorifics(contact)
        comp_core = _core_tokens(company)
        cont_core = _core_tokens(contact)
        call_core = _core_tokens(called_as)
        all_core = comp_core | cont_core | call_core

        score = 0.0
        reasons: list[str] = []

        # Exact matches (strongest signals)
        if q_clean == comp_c:
            score = max(score, 0.99)
            reasons.append("Exact company match")
        if q_clean == cont_c or (q_no_hon and q_no_hon == cont_no_hon):
            score = max(score, 0.98)
            reasons.append("Exact contact person match")
        if q_clean == call_c:
            score = max(score, 0.96)
            reasons.append(f"Exact called_as match ('{called_as}')")

        # Substring / strong token matching
        if q_no_hon and len(q_no_hon) >= 4:
            if q_no_hon == call_no_hon and q_no_hon != "":
                if score < 0.92:
                    score = max(score, 0.90)
                    reasons.append(f"Matches nickname '{called_as}'")
            elif f" {q_no_hon} " in f" {comp_c} ":
                score = max(score, 0.80)
                reasons.append("Company name contains query")
            elif f" {q_no_hon} " in f" {cont_c} ":
                score = max(score, 0.78)
                reasons.append("Contact name contains query")
            elif f" {q_no_hon} " in f" {call_c} ":
                score = max(score, 0.78)
                reasons.append(f"Nickname contains query ('{called_as}')")

        # Core token overlap (catches "Sharma" matching BOTH Sharma Constructions & Sharma Traders)
        if q_core:
            overlap = q_core & all_core
            if overlap:
                frac = len(overlap) / len(q_core)
                # Differentiate single-token generic surname vs multi-token specific match
                tok_score = 0.62 + 0.25 * frac
                if len(q_core) >= 2 and overlap == q_core:
                    tok_score = 0.92
                elif len(overlap) == 1 and len(q_core) == 1:
                    # Single name match (e.g., "Srinivas" or "Sharma")
                    # Slightly boost if exact first/last word of contact or called_as
                    only = next(iter(overlap))
                    if only in call_core:
                        tok_score = 0.76
                    elif only in cont_core:
                        tok_score = 0.74
                    else:
                        tok_score = 0.72
                if tok_score > score:
                    score = tok_score
                    reasons.append(f"Token match: {', '.join(sorted(overlap))}")

        # Fuzzy similarity fallback (catches transcription typos like "Srinivasa", "Shrma", "Kaverii")
        fuzzy_candidates = [
            (comp_c, "company"),
            (cont_no_hon, "contact"),
            (call_no_hon, "called_as"),
            (_strip_honorifics(company), "company"),
        ]
        best_fuzz = 0.0
        best_fuzz_field = ""
        for val, fname in fuzzy_candidates:
            if not val:
                continue
            r = _sim(q_no_hon or q_clean, val)
            # Also check fuzzy against individual words for single-word queries
            if len((q_no_hon or q_clean).split()) == 1:
                for w in val.split():
                    if len(w) >= 4:
                        rw = _sim(q_no_hon or q_clean, w) * 0.92
                        if rw > r:
                            r = rw
            if r > best_fuzz:
                best_fuzz = r
                best_fuzz_field = fname

        if best_fuzz >= 0.78 and best_fuzz * 0.92 > score:
            score = round(best_fuzz * 0.92, 3)
            reasons.append(f"Fuzzy {best_fuzz_field} similarity ({int(best_fuzz * 100)}%)")

        # Secondary disambiguation from context text (area, city, company type)
        if score >= 0.55 and ctx_clean:
            city_c = _clean(city)
            area_c = _clean(area)
            if area_c and len(area_c) >= 4 and area_c in ctx_clean:
                score = min(0.99, score + 0.14)
                reasons.append(f"Area match ({area})")
            elif city_c and len(city_c) >= 4 and city_c in ctx_clean:
                score = min(0.97, score + 0.06)
                reasons.append(f"City match ({city})")
            # Check if another distinctive word of company appears in context
            distinctive_comp = [w for w in comp_core if w not in q_core and len(w) >= 4]
            if any(w in ctx_clean for w in distinctive_comp):
                score = min(0.99, score + 0.12)
                reasons.append("Company keyword found in context")

        # Penalize if query explicitly states a city/area that clearly contradicts this client
        if score >= 0.55:
            known_cities = {_clean(x.get("city", "")) for x in clients if x.get("city")}
            mentioned_cities = {ct for ct in known_cities if ct and len(ct) >= 4 and ct in q_clean}
            if mentioned_cities and _clean(city) not in mentioned_cities:
                score = max(0.0, score - 0.15)
                reasons.append(f"City mismatch ({city})")

        if score >= 0.55:
            # Remove duplicate reasons while keeping order
            uniq_reasons = list(dict.fromkeys(reasons))
            scored.append((round(score, 3), c, "; ".join(uniq_reasons)))

    scored.sort(key=lambda item: (-item[0], item[1].get("client_id", "")))

    candidates = [
        {
            "client_id": c["client_id"],
            "company": c["company"],
            "contact_person": c["contact_person"],
            "called_as": c["called_as"],
            "city": c["city"],
            "area": c["area"],
            "status": c.get("status", ""),
            "preferred_language": c.get("preferred_language", ""),
            "score": sc,
            "reason": rsn,
        }
        for sc, c, rsn in scored[:5]
    ]

    if not scored or scored[0][0] < 0.60:
        return {
            "match_status": "unmatched",
            "client_id": "NEW",
            "client_name": raw_query,
            "matched_client": None,
            "confidence": scored[0][0] if scored else 0.0,
            "is_ambiguous": False,
            "match_reason": "No confident match found in master client list. Marked as NEW / UNMATCHED.",
            "candidates": candidates,
        }

    top_score, top_client, top_reason = scored[0]

    # Detect ambiguity: multiple close candidates (e.g. Sharma -> CL001 vs CL002; Srinivas -> CL003 vs CL023)
    close_matches = [s for s in scored if (top_score - s[0]) <= 0.10 and s[0] >= 0.62]
    if len(close_matches) >= 2 and top_score < 0.96:
        names = ", ".join(f"{c['client_id']} ({c['company']} — {c['contact_person']})" for _, c, _ in close_matches[:3])
        return {
            "match_status": "ambiguous",
            "client_id": "NEW",
            "client_name": raw_query,
            "matched_client": None,
            "confidence": top_score,
            "is_ambiguous": True,
            "match_reason": f"Ambiguous customer name '{raw_query}'. Possible matches: {names}. Please select the right client manually.",
            "candidates": candidates,
        }

    return {
        "match_status": "matched",
        "client_id": top_client["client_id"],
        "client_name": top_client["company"],
        "matched_client": top_client,
        "confidence": top_score,
        "is_ambiguous": False,
        "match_reason": top_reason,
        "candidates": candidates,
    }


def match_products(mentioned_items: list[str] | str, master_products: list[str]) -> list[str]:
    """Identify master catalog products referenced in transcript or extracted list."""
    if not master_products:
        return []
    if isinstance(mentioned_items, list):
        haystack = " ".join(str(x) for x in mentioned_items).lower()
    else:
        haystack = str(mentioned_items or "").lower()

    if not haystack.strip():
        return []

    matched: list[str] = []
    aliases = {
        "OPC 53 Cement": ["opc 53", "opc53", "opc cement", "53 grade"],
        "PPC Cement": ["ppc cement", "ppc"],
        "TMT Bars": ["tmt", "rebar", "steel bar", "sariya", "bars"],
        "AAC Blocks": ["aac", "aac block", "blocks"],
        "Wall Putty": ["wall putty", "putty"],
        "Waterproofing Compound": ["waterproof", "water proofing", "seepage"],
        "Tile Adhesive": ["tile adhesive", "adhesive", "tile glue"],
        "PVC Pipes": ["pvc pipe", "pvc"],
        "Roofing Sheets": ["roofing sheet", "roof sheet", "tin sheet", "sheet"],
        "Vitrified Tiles": ["vitrified", "tile", "tiles"],
    }

    for product in master_products:
        p_low = product.lower()
        if p_low in haystack:
            matched.append(product)
            continue
        for alias in aliases.get(product, []):
            if re.search(rf"\b{re.escape(alias)}\b", haystack):
                matched.append(product)
                break

    return matched
