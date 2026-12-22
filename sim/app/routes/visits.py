import json
from pathlib import Path

from flask import Blueprint, current_app, jsonify, request

from app.database import get_db
from app.routes.auth import admin_required
from app.services.ai_service import AIServiceError, extract_visits_from_transcript, transcribe_audio
from app.services.validation import normalize_extracted_visit, validate_visit_payload

visits_bp = Blueprint("visits", __name__, url_prefix="/api/visits")


def _row_to_visit(row, db=None, include_client=False):
    item = dict(row)
    for col, out_key in (
        ("requirements_json", "requirements"),
        ("concerns_json", "concerns"),
        ("matched_products_json", "matched_products"),
        ("match_candidates_json", "match_candidates"),
    ):
        raw = item.pop(col, "[]")
        try:
            item[out_key] = json.loads(raw or "[]")
        except Exception:
            item[out_key] = []
    item["is_ambiguous"] = bool(item.get("is_ambiguous"))
    if item.get("audio_filename"):
        item["playback_url"] = f"/api/audio/{item['audio_filename']}"
    else:
        item["playback_url"] = ""
    if include_client and db is not None and str(item.get("client_id", "")).upper().startswith("CL"):
        item["matched_client"] = current_app.dataset_repo.get_merged_client(item["client_id"], db)
    return item


def _insert_visit(db, data):
    cur = db.execute(
        """
        INSERT INTO visits (
            audio_file_id, client_id, client_name, raw_mentioned_name,
            match_status, match_confidence, match_reason, match_candidates_json,
            visit_date, summary, requirements_json, concerns_json, matched_products_json,
            next_action, follow_up_date, follow_up_status, mood,
            transcript, source_language, is_ambiguous, notes
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            data["audio_file_id"],
            data["client_id"],
            data["client_name"],
            data["raw_mentioned_name"],
            data["match_status"],
            data["match_confidence"],
            data["match_reason"],
            json.dumps(data["match_candidates"], ensure_ascii=False),
            data["visit_date"],
            data["summary"],
            json.dumps(data["requirements"], ensure_ascii=False),
            json.dumps(data["concerns"], ensure_ascii=False),
            json.dumps(data["matched_products"], ensure_ascii=False),
            data["next_action"],
            data["follow_up_date"],
            data["follow_up_status"],
            data["mood"],
            data["transcript"],
            data["source_language"],
            data["is_ambiguous"],
            data["notes"],
        ),
    )
    return cur.lastrowid


@visits_bp.route("", methods=["GET"])
def list_visits():
    db = get_db()
    q = (request.args.get("q") or "").strip().lower()
    client_id = (request.args.get("client_id") or "").strip().upper()
    mood = (request.args.get("mood") or "").strip().lower()
    match_status = (request.args.get("match_status") or "").strip().lower()
    has_fu = (request.args.get("has_follow_up") or "").strip().lower()

    clauses = []
    params = []
    if client_id:
        clauses.append("UPPER(v.client_id) = ?")
        params.append(client_id)
    if mood:
        clauses.append("LOWER(v.mood) = ?")
        params.append(mood)
    if match_status:
        clauses.append("LOWER(v.match_status) = ?")
        params.append(match_status)
    if has_fu == "true":
        clauses.append("v.follow_up_date != ''")
    elif has_fu == "false":
        clauses.append("v.follow_up_date = ''")
    if q:
        clauses.append(
            "(LOWER(v.client_name) LIKE ? OR LOWER(v.raw_mentioned_name) LIKE ? "
            "OR LOWER(v.summary) LIKE ? OR LOWER(v.next_action) LIKE ? "
            "OR LOWER(v.transcript) LIKE ? OR LOWER(v.client_id) LIKE ?)"
        )
        like = f"%{q}%"
        params.extend([like] * 6)

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = db.execute(
        f"SELECT v.*, a.stored_filename AS audio_filename, a.original_filename AS audio_original_name "
        f"FROM visits v LEFT JOIN audio_files a ON v.audio_file_id = a.id "
        f"{where_sql} ORDER BY v.visit_date DESC, v.id DESC",
        params,
    ).fetchall()

    visits = [_row_to_visit(r, db=db, include_client=True) for r in rows]
    return jsonify({"visits": visits, "total": len(visits)})


@visits_bp.route("/<int:visit_id>", methods=["GET"])
def get_visit(visit_id):
    db = get_db()
    row = db.execute(
        "SELECT v.*, a.stored_filename AS audio_filename, a.original_filename AS audio_original_name "
        "FROM visits v LEFT JOIN audio_files a ON v.audio_file_id = a.id WHERE v.id = ?",
        (visit_id,),
    ).fetchone()
    if not row:
        return jsonify({"error": f"Visit #{visit_id} not found."}), 404

    visit = _row_to_visit(row, db=db, include_client=True)
    draft_rows = db.execute(
        "SELECT * FROM follow_up_drafts WHERE visit_id = ? ORDER BY id DESC",
        (visit_id,),
    ).fetchall()
    drafts = []
    for d in draft_rows:
        dd = dict(d)
        try:
            dd["grounded_facts"] = json.loads(dd.pop("grounded_facts_json", "[]") or "[]")
        except Exception:
            dd["grounded_facts"] = []
        drafts.append(dd)
    visit["drafts"] = drafts
    return jsonify({"visit": visit})


@visits_bp.route("", methods=["POST"])
def create_visit():
    payload = request.get_json(silent=True)
    data, err = validate_visit_payload(payload)
    if err:
        return jsonify({"error": err}), 400

    db = get_db()
    # Canonicalize client name to master dataset when linked to an existing CL### ID (prevents duplicate/variant names)
    if data["client_id"].upper().startswith("CL"):
        client = current_app.dataset_repo.get_merged_client(data["client_id"], db)
        if client:
            data["client_id"] = client["client_id"]
            data["client_name"] = client["company"]
            data["match_status"] = "matched"
            data["is_ambiguous"] = 0

    visit_id = _insert_visit(db, data)
    db.commit()
    return get_visit(visit_id), 201


@visits_bp.route("/bulk", methods=["POST"])
def create_visits_bulk():
    payload = request.get_json(silent=True) or {}
    items = payload.get("visits")
    if not isinstance(items, list) or not items:
        return jsonify({"error": "visits must be a non-empty list."}), 400

    db = get_db()
    created_ids = []
    for idx, raw in enumerate(items):
        data, err = validate_visit_payload(raw)
        if err:
            db.rollback()
            return jsonify({"error": f"Visit #{idx + 1}: {err}"}), 400
        if data["client_id"].upper().startswith("CL"):
            client = current_app.dataset_repo.get_merged_client(data["client_id"], db)
            if client:
                data["client_id"] = client["client_id"]
                data["client_name"] = client["company"]
                data["match_status"] = "matched"
                data["is_ambiguous"] = 0
        created_ids.append(_insert_visit(db, data))
    db.commit()

    placeholders = ",".join(["?"] * len(created_ids))
    rows = db.execute(
        f"SELECT v.*, a.stored_filename AS audio_filename "
        f"FROM visits v LEFT JOIN audio_files a ON v.audio_file_id = a.id "
        f"WHERE v.id IN ({placeholders}) ORDER BY v.id ASC",
        created_ids,
    ).fetchall()
    return jsonify({
        "saved_count": len(created_ids),
        "visits": [_row_to_visit(r, db=db, include_client=True) for r in rows],
    }), 201


@visits_bp.route("/<int:visit_id>", methods=["PUT"])
def update_visit(visit_id):
    db = get_db()
    existing = db.execute("SELECT * FROM visits WHERE id = ?", (visit_id,)).fetchone()
    if not existing:
        return jsonify({"error": f"Visit #{visit_id} not found."}), 404

    payload = request.get_json(silent=True) or {}
    merged_input = {
        "audio_file_id": existing["audio_file_id"],
        "client_id": payload.get("client_id", existing["client_id"]),
        "client_name": payload.get("client_name", existing["client_name"]),
        "raw_mentioned_name": payload.get("raw_mentioned_name", existing["raw_mentioned_name"]),
        "match_status": payload.get("match_status", existing["match_status"]),
        "match_confidence": payload.get("match_confidence", existing["match_confidence"]),
        "match_reason": payload.get("match_reason", existing["match_reason"]),
        "match_candidates": payload.get("match_candidates", json.loads(existing["match_candidates_json"] or "[]")),
        "visit_date": payload.get("visit_date", existing["visit_date"]),
        "summary": payload.get("summary", existing["summary"]),
        "requirements": payload.get("requirements", json.loads(existing["requirements_json"] or "[]")),
        "concerns": payload.get("concerns", json.loads(existing["concerns_json"] or "[]")),
        "matched_products": payload.get("matched_products", json.loads(existing["matched_products_json"] or "[]")),
        "next_action": payload.get("next_action", existing["next_action"]),
        "follow_up_date": payload.get("follow_up_date", existing["follow_up_date"]),
        "follow_up_status": payload.get("follow_up_status", existing["follow_up_status"]),
        "mood": payload.get("mood", existing["mood"]),
        "transcript": payload.get("transcript", existing["transcript"]),
        "source_language": payload.get("source_language", existing["source_language"]),
        "is_ambiguous": payload.get("is_ambiguous", bool(existing["is_ambiguous"])),
        "notes": payload.get("notes", existing["notes"]),
    }

    data, err = validate_visit_payload(merged_input)
    if err:
        return jsonify({"error": err}), 400

    # When manually linked to an existing CL### ID, enforce canonical company name to avoid duplicates
    if data["client_id"].upper().startswith("CL"):
        client = current_app.dataset_repo.get_merged_client(data["client_id"], db)
        if client:
            data["client_id"] = client["client_id"]
            data["client_name"] = client["company"]
            data["match_status"] = "matched"
            data["is_ambiguous"] = 0
            data["match_reason"] = payload.get("match_reason") or f"Linked to master client {client['client_id']} ({client['company']})."

    db.execute(
        """
        UPDATE visits SET
            client_id = ?, client_name = ?, raw_mentioned_name = ?,
            match_status = ?, match_confidence = ?, match_reason = ?, match_candidates_json = ?,
            visit_date = ?, summary = ?, requirements_json = ?, concerns_json = ?, matched_products_json = ?,
            next_action = ?, follow_up_date = ?, follow_up_status = ?, mood = ?,
            transcript = ?, source_language = ?, is_ambiguous = ?, notes = ?,
            updated_at = datetime('now')
        WHERE id = ?
        """,
        (
            data["client_id"], data["client_name"], data["raw_mentioned_name"],
            data["match_status"], data["match_confidence"], data["match_reason"],
            json.dumps(data["match_candidates"], ensure_ascii=False),
            data["visit_date"], data["summary"],
            json.dumps(data["requirements"], ensure_ascii=False),
            json.dumps(data["concerns"], ensure_ascii=False),
            json.dumps(data["matched_products"], ensure_ascii=False),
            data["next_action"], data["follow_up_date"], data["follow_up_status"], data["mood"],
            data["transcript"], data["source_language"], data["is_ambiguous"], data["notes"],
            visit_id,
        ),
    )
    db.commit()
    return get_visit(visit_id)


@visits_bp.route("/<int:visit_id>", methods=["DELETE"])
@admin_required
def delete_visit(visit_id):
    db = get_db()
    cur = db.execute("DELETE FROM visits WHERE id = ?", (visit_id,))
    db.commit()
    if cur.rowcount == 0:
        return jsonify({"error": f"Visit #{visit_id} not found."}), 404
    return jsonify({"message": f"Visit #{visit_id} deleted."})


@visits_bp.route("/extract", methods=["POST"])
def extract_from_transcript_endpoint():
    """Run real LLM extraction + deterministic date/client/product matching on transcript text."""
    payload = request.get_json(silent=True) or {}
    transcript = (payload.get("transcript") or "").strip()
    audio_file_id = payload.get("audio_file_id")
    if not transcript:
        return jsonify({"error": "transcript is required."}), 400

    db = get_db()
    repo = current_app.dataset_repo
    clients = repo.get_merged_clients(db)
    products = repo.products
    ref_date = current_app.config["REFERENCE_DATE"]

    try:
        llm_result = extract_visits_from_transcript(
            transcript=transcript,
            clients=clients,
            products=products,
            reference_date=ref_date,
        )
    except AIServiceError as exc:
        return jsonify({"error": exc.message, "error_code": exc.error_code}), exc.status_code

    normalized_visits = [
        normalize_extracted_visit(
            raw_visit=rv,
            clients=clients,
            master_products=products,
            reference_date=ref_date,
            full_transcript=transcript,
        )
        for rv in llm_result.get("visits", [])
    ]
    for v in normalized_visits:
        v["audio_file_id"] = audio_file_id
        v["source_language"] = llm_result.get("source_language", "")

    return jsonify({
        "audio_quality": llm_result.get("audio_quality", "clear"),
        "quality_note": llm_result.get("quality_note", ""),
        "source_language": llm_result.get("source_language", ""),
        "reference_date": ref_date,
        "transcript": transcript,
        "model": llm_result.get("model", ""),
        "visits": normalized_visits,
    })


@visits_bp.route("/process-audio", methods=["POST"])
def process_audio_end_to_end():
    """Transcribe an uploaded audio file with Whisper, then extract & match visits with LLM."""
    payload = request.get_json(silent=True) or {}
    audio_file_id = payload.get("audio_file_id")
    language_hint = (payload.get("language") or "auto").strip().lower()
    if not audio_file_id:
        return jsonify({"error": "audio_file_id is required."}), 400

    db = get_db()
    row = db.execute("SELECT * FROM audio_files WHERE id = ?", (audio_file_id,)).fetchone()
    if not row:
        return jsonify({"error": f"Audio file #{audio_file_id} not found."}), 404

    repo = current_app.dataset_repo
    clients = repo.get_merged_clients(db)
    products = repo.products
    ref_date = current_app.config["REFERENCE_DATE"]
    audio_path = Path(current_app.config["UPLOAD_FOLDER"]) / row["stored_filename"]

    try:
        stt = transcribe_audio(
            audio_path=audio_path,
            clients=clients,
            products=products,
            language_hint=None if language_hint == "auto" else language_hint,
        )
        db.execute(
            "UPDATE audio_files SET transcript = ?, detected_language = ?, transcription_status = 'completed', transcription_error = NULL WHERE id = ?",
            (stt["transcript"], stt["detected_language"], audio_file_id),
        )
        db.commit()

        llm_result = extract_visits_from_transcript(
            transcript=stt["transcript"],
            clients=clients,
            products=products,
            reference_date=ref_date,
        )
    except AIServiceError as exc:
        if exc.error_code in {"WHISPER_API_ERROR", "EMPTY_TRANSCRIPT", "INVALID_AUDIO", "AUDIO_PROCESSING_ERROR"}:
            db.execute(
                "UPDATE audio_files SET transcription_status = 'failed', transcription_error = ? WHERE id = ?",
                (exc.message, audio_file_id),
            )
            db.commit()
        return jsonify({"error": exc.message, "error_code": exc.error_code}), exc.status_code

    normalized_visits = [
        normalize_extracted_visit(
            raw_visit=rv,
            clients=clients,
            master_products=products,
            reference_date=ref_date,
            full_transcript=stt["transcript"],
        )
        for rv in llm_result.get("visits", [])
    ]
    for v in normalized_visits:
        v["audio_file_id"] = audio_file_id
        v["source_language"] = llm_result.get("source_language") or stt["detected_language"]

    return jsonify({
        "audio_file_id": audio_file_id,
        "playback_url": f"/api/audio/{row['stored_filename']}",
        "transcript": stt["transcript"],
        "detected_language": stt["detected_language"],
        "whisper_model": stt["model"],
        "llm_model": llm_result.get("model", ""),
        "audio_quality": llm_result.get("audio_quality", "clear"),
        "quality_note": llm_result.get("quality_note", ""),
        "source_language": llm_result.get("source_language") or stt["detected_language"],
        "reference_date": ref_date,
        "visits": normalized_visits,
    })
