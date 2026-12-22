import datetime as dt
import json
from collections import Counter

from flask import Blueprint, current_app, jsonify

from app.database import get_db
from app.services.ai_service import get_provider_status
from app.services.date_resolver import parse_reference_date

dashboard_bp = Blueprint("dashboard", __name__, url_prefix="/api")


def _serialize_visit_row(row):
    item = dict(row)
    for key, target in (
        ("requirements_json", "requirements"),
        ("concerns_json", "concerns"),
        ("matched_products_json", "matched_products"),
        ("match_candidates_json", "match_candidates"),
    ):
        raw = item.pop(key, "[]")
        try:
            item[target] = json.loads(raw or "[]")
        except Exception:
            item[target] = []
    item["is_ambiguous"] = bool(item.get("is_ambiguous"))
    return item


@dashboard_bp.route("/config/status", methods=["GET"])
def config_status():
    """Return safe configuration state (never exposes secret API keys)."""
    ref_str = current_app.config["REFERENCE_DATE"]
    ref_date = parse_reference_date(ref_str)
    repo = current_app.dataset_repo
    providers = get_provider_status()
    return jsonify({
        "reference_date": ref_str,
        "reference_date_label": ref_date.strftime("%A, %d %B %Y"),
        "dataset_loaded": repo.error is None,
        "dataset_file": repo.xlsx_path.name,
        "dataset_error": repo.error,
        "stt_configured": providers["stt_configured"],
        "stt_provider": providers["stt_provider"],
        "whisper_model": providers["whisper_model"],
        "llm_configured": providers["llm_configured"],
        "llm_provider": providers["llm_provider"],
        "llm_model": providers["llm_model"],
        "allowed_audio_extensions": sorted(current_app.config.get("ALLOWED_AUDIO_EXTENSIONS", set())),
        "max_upload_mb": int(current_app.config.get("MAX_CONTENT_LENGTH", 25 * 1024 * 1024) / (1024 * 1024)),
    })


@dashboard_bp.route("/dataset/summary", methods=["GET"])
def dataset_summary():
    repo = current_app.dataset_repo
    return jsonify(repo.get_schema_summary())


@dashboard_bp.route("/dashboard", methods=["GET"])
def dashboard_overview():
    db = get_db()
    repo = current_app.dataset_repo
    clients = repo.get_merged_clients(db)
    ref_str = current_app.config["REFERENCE_DATE"]
    ref_date = parse_reference_date(ref_str)

    # Customer statistics from the real T2 Data master client list
    status_counts = Counter(c.get("status") or "Unspecified" for c in clients)
    lang_counts = Counter(c.get("preferred_language") or "Unspecified" for c in clients)
    type_counts = Counter(c.get("client_type") or "Unspecified" for c in clients)
    city_counts = Counter(c.get("city") or "Unspecified" for c in clients)
    open_note_counts = Counter(c.get("open_note") or "None" for c in clients)

    product_demand = Counter()
    for c in clients:
        for p in c.get("products_list", []):
            product_demand[p] += 1

    # Clients needing outreach based on dataset last_visit_date & status
    dormant_or_open = []
    for c in clients:
        lvd = c.get("last_visit_date", "")
        days_since = None
        if lvd:
            try:
                days_since = (ref_date - dt.date.fromisoformat(lvd)).days
            except ValueError:
                days_since = None
        if c.get("status") == "Dormant" or (c.get("open_note") and c.get("open_note") != "No open items"):
            dormant_or_open.append({
                "client_id": c["client_id"],
                "company": c["company"],
                "contact_person": c["contact_person"],
                "city": c["city"],
                "status": c["status"],
                "open_note": c["open_note"],
                "last_visit_date": lvd,
                "days_since_last_visit": days_since,
            })
    dormant_or_open.sort(key=lambda x: (x["days_since_last_visit"] is None, -(x["days_since_last_visit"] or 0)))

    # Visit statistics from real SQLite records (zero fake records)
    total_visits = db.execute("SELECT COUNT(*) FROM visits").fetchone()[0]
    matched_visits = db.execute("SELECT COUNT(*) FROM visits WHERE match_status = 'matched'").fetchone()[0]
    ambiguous_visits = db.execute("SELECT COUNT(*) FROM visits WHERE match_status = 'ambiguous' OR is_ambiguous = 1").fetchone()[0]
    unmatched_visits = db.execute("SELECT COUNT(*) FROM visits WHERE match_status = 'unmatched' AND is_ambiguous = 0").fetchone()[0]
    unique_clients_visited = db.execute(
        "SELECT COUNT(DISTINCT client_id) FROM visits WHERE client_id LIKE 'CL%'"
    ).fetchone()[0]

    mood_rows = db.execute("SELECT mood, COUNT(*) AS cnt FROM visits GROUP BY mood").fetchall()
    mood_counts = {r["mood"]: r["cnt"] for r in mood_rows}

    recent_rows = db.execute(
        "SELECT v.*, a.stored_filename AS audio_filename "
        "FROM visits v LEFT JOIN audio_files a ON v.audio_file_id = a.id "
        "ORDER BY v.visit_date DESC, v.id DESC LIMIT 6"
    ).fetchall()
    recent_visits = [_serialize_visit_row(r) for r in recent_rows]

    # Follow-up reminders from saved visits
    fu_rows = db.execute(
        "SELECT * FROM visits "
        "WHERE follow_up_date != '' AND follow_up_status = 'pending' "
        "ORDER BY follow_up_date ASC, id DESC LIMIT 10"
    ).fetchall()
    follow_ups = []
    overdue_count = 0
    due_today_count = 0
    upcoming_count = 0
    for r in fu_rows:
        v = _serialize_visit_row(r)
        if v["follow_up_date"] < ref_str:
            bucket = "overdue"
            overdue_count += 1
        elif v["follow_up_date"] == ref_str:
            bucket = "today"
            due_today_count += 1
        else:
            bucket = "upcoming"
            upcoming_count += 1
        v["due_bucket"] = bucket
        follow_ups.append(v)

    total_pending_fu = db.execute(
        "SELECT COUNT(*) FROM visits WHERE follow_up_date != '' AND follow_up_status = 'pending'"
    ).fetchone()[0]

    return jsonify({
        "reference_date": ref_str,
        "reference_date_label": ref_date.strftime("%A, %d %B %Y"),
        "visits": {
            "total": total_visits,
            "matched": matched_visits,
            "ambiguous": ambiguous_visits,
            "unmatched": unmatched_visits,
            "unique_clients_visited": unique_clients_visited,
            "mood_breakdown": mood_counts,
            "pending_follow_ups": total_pending_fu,
            "overdue_follow_ups": overdue_count,
            "due_today_follow_ups": due_today_count,
            "upcoming_follow_ups": upcoming_count,
        },
        "recent_visits": recent_visits,
        "follow_up_reminders": follow_ups,
        "customers": {
            "total_master_clients": len(clients),
            "total_products": len(repo.products),
            "status_breakdown": dict(status_counts),
            "language_breakdown": dict(lang_counts),
            "client_type_breakdown": dict(type_counts),
            "city_breakdown": dict(city_counts.most_common(10)),
            "open_note_breakdown": dict(open_note_counts),
            "product_demand": dict(product_demand.most_common()),
            "attention_queue": dormant_or_open[:8],
        },
    })
