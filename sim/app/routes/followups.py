import json

from flask import Blueprint, current_app, jsonify, request

from app.database import get_db
from app.routes.auth import admin_required
from app.services.ai_service import AIServiceError, generate_follow_up_draft
from app.services.validation import (
    ALLOWED_CHANNELS,
    ALLOWED_DRAFT_LANGUAGES,
    ALLOWED_FOLLOW_UP_STATUS,
)

followups_bp = Blueprint("followups", __name__, url_prefix="/api/followups")


def _hydrate_visit(row):
    item = dict(row)
    for col, key in (
        ("requirements_json", "requirements"),
        ("concerns_json", "concerns"),
        ("matched_products_json", "matched_products"),
        ("match_candidates_json", "match_candidates"),
    ):
        try:
            item[key] = json.loads(item.pop(col, "[]") or "[]")
        except Exception:
            item[key] = []
    item["is_ambiguous"] = bool(item.get("is_ambiguous"))
    return item


@followups_bp.route("", methods=["GET"])
def list_follow_ups():
    db = get_db()
    ref_str = current_app.config["REFERENCE_DATE"]
    status_filter = (request.args.get("status") or "").strip().lower()

    sql = (
        "SELECT v.*, "
        "(SELECT COUNT(*) FROM follow_up_drafts d WHERE d.visit_id = v.id) AS draft_count "
        "FROM visits v WHERE v.follow_up_date != ''"
    )
    params = []
    if status_filter and status_filter in ALLOWED_FOLLOW_UP_STATUS:
        sql += " AND v.follow_up_status = ?"
        params.append(status_filter)
    sql += " ORDER BY v.follow_up_date ASC, v.id DESC"

    rows = db.execute(sql, params).fetchall()
    items = []
    overdue = today = upcoming = completed = 0
    for r in rows:
        v = _hydrate_visit(r)
        if v["follow_up_status"] == "completed":
            v["due_bucket"] = "completed"
            completed += 1
        elif v["follow_up_status"] == "dismissed":
            v["due_bucket"] = "dismissed"
        elif v["follow_up_date"] < ref_str:
            v["due_bucket"] = "overdue"
            overdue += 1
        elif v["follow_up_date"] == ref_str:
            v["due_bucket"] = "today"
            today += 1
        else:
            v["due_bucket"] = "upcoming"
            upcoming += 1
        if str(v.get("client_id", "")).upper().startswith("CL"):
            v["matched_client"] = current_app.dataset_repo.get_merged_client(v["client_id"], db)
        items.append(v)

    # Also return visits without a follow-up date so reps can see unscheduled items honestly
    no_date_rows = db.execute(
        "SELECT id, client_id, client_name, visit_date, summary, next_action, mood "
        "FROM visits WHERE follow_up_date = '' ORDER BY visit_date DESC, id DESC LIMIT 20"
    ).fetchall()

    return jsonify({
        "reference_date": ref_str,
        "summary": {
            "overdue": overdue,
            "today": today,
            "upcoming": upcoming,
            "completed": completed,
            "without_date": len(no_date_rows),
        },
        "follow_ups": items,
        "visits_without_date": [dict(r) for r in no_date_rows],
    })


@followups_bp.route("/<int:visit_id>/status", methods=["PATCH"])
def update_follow_up_status(visit_id):
    payload = request.get_json(silent=True) or {}
    new_status = (payload.get("follow_up_status") or "").strip().lower()
    if new_status not in ALLOWED_FOLLOW_UP_STATUS:
        return jsonify({"error": f"follow_up_status must be one of {sorted(ALLOWED_FOLLOW_UP_STATUS)}."}), 400

    db = get_db()
    cur = db.execute(
        "UPDATE visits SET follow_up_status = ?, updated_at = datetime('now') WHERE id = ?",
        (new_status, visit_id),
    )
    db.commit()
    if cur.rowcount == 0:
        return jsonify({"error": f"Visit #{visit_id} not found."}), 404
    return jsonify({"visit_id": visit_id, "follow_up_status": new_status})


@followups_bp.route("/draft", methods=["POST"])
def create_follow_up_draft():
    """Generate an editable WhatsApp or Email draft strictly grounded in transcript + dataset.

    Never sends messages automatically.
    """
    payload = request.get_json(silent=True) or {}
    visit_id = payload.get("visit_id")
    channel = (payload.get("channel") or "whatsapp").strip().lower()
    language = (payload.get("language") or "english").strip().lower()

    if not visit_id:
        return jsonify({"error": "visit_id is required."}), 400
    if channel not in ALLOWED_CHANNELS:
        return jsonify({"error": f"channel must be one of {sorted(ALLOWED_CHANNELS)}."}), 400
    if language not in ALLOWED_DRAFT_LANGUAGES:
        return jsonify({"error": f"language must be one of {sorted(ALLOWED_DRAFT_LANGUAGES)}."}), 400

    db = get_db()
    row = db.execute("SELECT * FROM visits WHERE id = ?", (visit_id,)).fetchone()
    if not row:
        return jsonify({"error": f"Visit #{visit_id} not found."}), 404

    visit = _hydrate_visit(row)
    client_record = None
    if str(visit.get("client_id", "")).upper().startswith("CL"):
        client_record = current_app.dataset_repo.get_merged_client(visit["client_id"], db)

    try:
        generated = generate_follow_up_draft(
            visit=visit,
            client_record=client_record,
            channel=channel,
            language=language,
        )
    except AIServiceError as exc:
        return jsonify({"error": exc.message, "error_code": exc.error_code}), exc.status_code

    cur = db.execute(
        "INSERT INTO follow_up_drafts (visit_id, channel, language, subject, body, grounded_facts_json) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (
            visit_id,
            channel,
            language,
            generated["subject"],
            generated["body"],
            json.dumps(generated["grounded_facts"], ensure_ascii=False),
        ),
    )
    db.commit()

    return jsonify({
        "draft": {
            "id": cur.lastrowid,
            "visit_id": visit_id,
            "channel": channel,
            "language": language,
            "subject": generated["subject"],
            "body": generated["body"],
            "grounded_facts": generated["grounded_facts"],
            "model": generated["model"],
            "auto_sent": False,
        }
    }), 201


@followups_bp.route("/drafts", methods=["GET"])
def list_drafts():
    db = get_db()
    visit_id = request.args.get("visit_id")
    if visit_id:
        rows = db.execute(
            "SELECT d.*, v.client_name, v.client_id FROM follow_up_drafts d "
            "JOIN visits v ON d.visit_id = v.id WHERE d.visit_id = ? ORDER BY d.id DESC",
            (visit_id,),
        ).fetchall()
    else:
        rows = db.execute(
            "SELECT d.*, v.client_name, v.client_id FROM follow_up_drafts d "
            "JOIN visits v ON d.visit_id = v.id ORDER BY d.id DESC LIMIT 50"
        ).fetchall()

    drafts = []
    for r in rows:
        item = dict(r)
        try:
            item["grounded_facts"] = json.loads(item.pop("grounded_facts_json", "[]") or "[]")
        except Exception:
            item["grounded_facts"] = []
        item["auto_sent"] = False
        drafts.append(item)
    return jsonify({"drafts": drafts})


@followups_bp.route("/drafts/<int:draft_id>", methods=["PUT"])
def update_draft(draft_id):
    payload = request.get_json(silent=True) or {}
    body = str(payload.get("body") or "").strip()
    subject = str(payload.get("subject") or "").strip()
    if not body:
        return jsonify({"error": "Draft body cannot be empty."}), 400

    db = get_db()
    cur = db.execute(
        "UPDATE follow_up_drafts SET subject = ?, body = ?, updated_at = datetime('now') WHERE id = ?",
        (subject, body, draft_id),
    )
    db.commit()
    if cur.rowcount == 0:
        return jsonify({"error": f"Draft #{draft_id} not found."}), 404
    return jsonify({"message": "Draft saved.", "id": draft_id, "subject": subject, "body": body})


@followups_bp.route("/drafts/<int:draft_id>", methods=["DELETE"])
@admin_required
def delete_draft(draft_id):
    db = get_db()
    cur = db.execute("DELETE FROM follow_up_drafts WHERE id = ?", (draft_id,))
    db.commit()
    if cur.rowcount == 0:
        return jsonify({"error": f"Draft #{draft_id} not found."}), 404
    return jsonify({"message": f"Draft #{draft_id} deleted."})
