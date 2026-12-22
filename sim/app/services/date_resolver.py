"""Deterministic relative date resolution anchored to the app reference date.

Follows T2 Instructions strictly:
- Reference date defaults to Tuesday, 22 December 2026 (2026-12-22).
- "Next <weekday>" is ALWAYS the first such weekday strictly AFTER the reference date.
- Leaves follow_up_date blank ("") when no date is mentioned or resolvable.
"""

from __future__ import annotations

import datetime as dt
import re


WEEKDAYS = {
    "monday": 0, "mon": 0,
    "tuesday": 1, "tue": 1, "tues": 1,
    "wednesday": 2, "wed": 2,
    "thursday": 3, "thu": 3, "thur": 3, "thurs": 3,
    "friday": 4, "fri": 4,
    "saturday": 5, "sat": 5,
    "sunday": 6, "sun": 6,
    # Common Telugu weekday transliterations
    "somavaram": 0, "mangalavaram": 1, "budhavaram": 2,
    "guruvaram": 3, "sukravaram": 4, "sanivaram": 5, "adivaram": 6,
    # Common Hindi weekday transliterations
    "somwar": 0, "mangalwar": 1, "budhwar": 2,
    "guruwar": 3, "shukrawar": 4, "shaniwar": 5, "raviwar": 6,
}

MONTHS = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
    "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7,
    "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
}


def parse_reference_date(ref_date_str: str) -> dt.date:
    try:
        return dt.date.fromisoformat(str(ref_date_str).strip())
    except ValueError:
        return dt.date(2026, 12, 22)


def next_weekday_after(ref: dt.date, target_weekday: int) -> dt.date:
    """Return the first occurrence of target_weekday strictly AFTER ref."""
    days_ahead = (target_weekday - ref.weekday()) % 7
    if days_ahead == 0:
        days_ahead = 7
    return ref + dt.timedelta(days=days_ahead)


def resolve_date_phrase(raw_phrase: str | None, reference_date: str = "2026-12-22") -> str:
    """Resolve an explicit or relative date string to YYYY-MM-DD, or '' if none/invalid."""
    if not raw_phrase:
        return ""
    text = str(raw_phrase).strip()
    if not text or text.lower() in {"none", "null", "n/a", "na", "blank", "not mentioned", "unknown", "-"}:
        return ""

    ref = parse_reference_date(reference_date)

    # Already ISO YYYY-MM-DD
    m_iso = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", text)
    if m_iso:
        try:
            return dt.date(int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3))).isoformat()
        except ValueError:
            return ""

    low = text.lower()
    low = re.sub(r"[,\.]", " ", low)
    low = re.sub(r"\s+", " ", low).strip()

    # Exact relative day phrases (English + Telugu + Hindi transliterations)
    if re.search(r"\b(day after tomorrow|ellundi|parson|parso)\b", low):
        return (ref + dt.timedelta(days=2)).isoformat()
    if re.search(r"\b(tomorrow|repu|kal)\b", low):
        return (ref + dt.timedelta(days=1)).isoformat()
    if re.search(r"\b(today|eroju|ee roju|aaj)\b", low):
        return ref.isoformat()
    if re.search(r"\b(yesterday|ninna)\b", low):
        return (ref - dt.timedelta(days=1)).isoformat()

    # "in N days" / "after N days"
    m_in = re.search(r"\b(?:in|after)\s+(\d{1,3})\s+days?\b", low)
    if m_in:
        return (ref + dt.timedelta(days=int(m_in.group(1)))).isoformat()

    # "in N weeks" / "next week"
    m_wk = re.search(r"\b(?:in|after)\s+(\d{1,2})\s+weeks?\b", low)
    if m_wk:
        return (ref + dt.timedelta(weeks=int(m_wk.group(1)))).isoformat()
    if re.fullmatch(r"next week", low):
        return (ref + dt.timedelta(days=7)).isoformat()

    # "next <weekday>", "on <weekday>", "this <weekday>", or bare weekday
    weekday_pat = "|".join(sorted(WEEKDAYS.keys(), key=len, reverse=True))
    m_wd = re.search(rf"\b(?:next|this|on|by)?\s*({weekday_pat})\b", low)
    if m_wd:
        wd = WEEKDAYS[m_wd.group(1)]
        return next_weekday_after(ref, wd).isoformat()

    # DD/MM/YYYY or DD-MM-YYYY
    m_dmy = re.fullmatch(r"(\d{1,2})[/-](\d{1,2})[/-](\d{2,4})", low)
    if m_dmy:
        d, m, y = int(m_dmy.group(1)), int(m_dmy.group(2)), int(m_dmy.group(3))
        if y < 100:
            y += 2000
        try:
            return dt.date(y, m, d).isoformat()
        except ValueError:
            return ""

    # "28 December", "28th Dec 2026", "Dec 28"
    month_pat = "|".join(sorted(MONTHS.keys(), key=len, reverse=True))
    m_dm = re.search(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+({month_pat})(?:\s+(\d{{4}}))?\b", low)
    if m_dm:
        d = int(m_dm.group(1))
        m = MONTHS[m_dm.group(2)]
        y = int(m_dm.group(3)) if m_dm.group(3) else ref.year
        try:
            candidate = dt.date(y, m, d)
            if not m_dm.group(3) and candidate < ref:
                candidate = dt.date(y + 1, m, d)
            return candidate.isoformat()
        except ValueError:
            return ""

    m_md = re.search(rf"\b({month_pat})\s+(\d{{1,2}})(?:st|nd|rd|th)?(?:\s+(\d{{4}}))?\b", low)
    if m_md:
        m = MONTHS[m_md.group(1)]
        d = int(m_md.group(2))
        y = int(m_md.group(3)) if m_md.group(3) else ref.year
        try:
            candidate = dt.date(y, m, d)
            if not m_md.group(3) and candidate < ref:
                candidate = dt.date(y + 1, m, d)
            return candidate.isoformat()
        except ValueError:
            return ""

    return ""


def is_valid_iso_date(value: str) -> bool:
    if not value:
        return True
    try:
        dt.date.fromisoformat(value)
        return True
    except ValueError:
        return False
