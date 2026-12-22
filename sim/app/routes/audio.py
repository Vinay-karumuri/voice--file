import uuid
from pathlib import Path

from flask import Blueprint, current_app, jsonify, request, send_from_directory
from werkzeug.utils import secure_filename

from app.database import get_db
from app.services.ai_service import AIServiceError, transcribe_audio
from app.services.validation import allowed_audio_file

audio_bp = Blueprint("audio", __name__, url_prefix="/api/audio")


@audio_bp.route("/upload", methods=["POST"])
def upload_audio():
    if "audio" not in request.files:
        return jsonify({"error": "No audio file provided (expected form field 'audio')."}), 400

    file = request.files["audio"]
    original_name = (file.filename or "").strip()
    if not original_name:
        return jsonify({"error": "Selected file has no filename."}), 400

    allowed = current_app.config["ALLOWED_AUDIO_EXTENSIONS"]
    if not allowed_audio_file(original_name, allowed):
        return jsonify({
            "error": f"Unsupported audio format. Allowed formats: {', '.join(sorted(allowed))}.",
        }), 400

    safe_orig = secure_filename(original_name) or "recording.webm"
    ext = safe_orig.rsplit(".", 1)[1].lower()
    stored_name = f"{uuid.uuid4().hex}.{ext}"

    upload_dir = Path(current_app.config["UPLOAD_FOLDER"])
    upload_dir.mkdir(parents=True, exist_ok=True)
    dest = upload_dir / stored_name
    file.save(str(dest))

    size_bytes = dest.stat().st_size if dest.exists() else 0
    if size_bytes < 128:
        try:
            dest.unlink(missing_ok=True)
        except Exception:
            pass
        return jsonify({"error": "Audio file is empty or too small to contain speech."}), 400

    source_type = (request.form.get("source_type") or "upload").strip().lower()
    if source_type not in {"record", "upload"}:
        source_type = "upload"

    db = get_db()
    cur = db.execute(
        "INSERT INTO audio_files (stored_filename, original_filename, mime_type, file_size_bytes, source_type) "
        "VALUES (?, ?, ?, ?, ?)",
        (stored_name, original_name, file.mimetype or "audio/octet-stream", size_bytes, source_type),
    )
    db.commit()

    return jsonify({
        "id": cur.lastrowid,
        "stored_filename": stored_name,
        "original_filename": original_name,
        "mime_type": file.mimetype or "audio/octet-stream",
        "file_size_bytes": size_bytes,
        "source_type": source_type,
        "playback_url": f"/api/audio/{stored_name}",
    }), 201


@audio_bp.route("/files", methods=["GET"])
def list_audio_files():
    db = get_db()
    rows = db.execute("SELECT * FROM audio_files ORDER BY id DESC LIMIT 50").fetchall()
    items = []
    for r in rows:
        item = dict(r)
        item["playback_url"] = f"/api/audio/{item['stored_filename']}"
        items.append(item)
    return jsonify({"files": items})


@audio_bp.route("/<path:filename>", methods=["GET"])
def serve_audio(filename):
    safe_name = secure_filename(filename)
    if safe_name != filename:
        return jsonify({"error": "Invalid filename."}), 400
    upload_dir = Path(current_app.config["UPLOAD_FOLDER"])
    target = upload_dir / safe_name
    if not target.exists():
        return jsonify({"error": "Audio file not found."}), 404
    return send_from_directory(str(upload_dir.resolve()), safe_name, conditional=True)


@audio_bp.route("/transcribe", methods=["POST"])
def transcribe_uploaded_audio():
    payload = request.get_json(silent=True) or {}
    audio_file_id = payload.get("audio_file_id")
    language_hint = (payload.get("language") or "auto").strip().lower()
    if language_hint not in {"auto", "en", "te", "hi"}:
        language_hint = "auto"

    if not audio_file_id:
        return jsonify({"error": "audio_file_id is required."}), 400

    db = get_db()
    row = db.execute("SELECT * FROM audio_files WHERE id = ?", (audio_file_id,)).fetchone()
    if not row:
        return jsonify({"error": f"Audio file #{audio_file_id} not found."}), 404

    audio_path = Path(current_app.config["UPLOAD_FOLDER"]) / row["stored_filename"]
    clients = current_app.dataset_repo.get_merged_clients(db)
    products = current_app.dataset_repo.products

    try:
        result = transcribe_audio(
            audio_path=audio_path,
            clients=clients,
            products=products,
            language_hint=None if language_hint == "auto" else language_hint,
        )
    except AIServiceError as exc:
        db.execute(
            "UPDATE audio_files SET transcription_status = 'failed', transcription_error = ? WHERE id = ?",
            (exc.message, audio_file_id),
        )
        db.commit()
        return jsonify({"error": exc.message, "error_code": exc.error_code}), exc.status_code

    db.execute(
        "UPDATE audio_files SET transcript = ?, detected_language = ?, transcription_status = 'completed', transcription_error = NULL WHERE id = ?",
        (result["transcript"], result["detected_language"], audio_file_id),
    )
    db.commit()

    return jsonify({
        "audio_file_id": audio_file_id,
        "transcript": result["transcript"],
        "detected_language": result["detected_language"],
        "model": result["model"],
        "playback_url": f"/api/audio/{row['stored_filename']}",
    })
