import json

from flask import Blueprint, current_app, jsonify, request

from app.database import get_db
from app.routes.auth import admin_required
from app.services.client_matcher import match_client

clients_bp = Blueprint("clients", __name__, url_prefix="/api/clients")

EDITABLE_CLIENT_FIELDS = (
    "company", "contact_person", "called_as", "designation",
    "city", "area", "preferred_language", "client_type",
    "phone", "email", "products_of_interest", "status", "open_note",
)


def _visit_counts_map(db):
    rows = db.execute(
        "SELECT client_id, COUNT(*) AS cnt, MAX(visit_date) AS latest_logged "
        "FROM visits WHERE client_id LIKE 'CL%' GROUP BY client_id"
    ).fetchall()
    return {r["client_id"]: {"logged_visit_count": r["cnt"], "latest_logged_visit": r["latest_logged"]} for r in rows}


@clients_bp.route("", methods=["GET"])
def list_clients():
    db = get_db()
    repo = current_app.dataset_repo
    clients = repo.get_merged_clients(db)
    vmap = _visit_counts_map(db)

    q = (request.args.get("q") or "").strip().lower()
    status = (request.args.get("status") or "").strip().lower()
    language = (request.args.get("language") or "").strip().lower()
    city = (request.args.get("city") or "").strip().lower()
    client_type = (request.args.get("client_type") or "").strip().lower()

    results = []
    for c in clients:
        if status and c.get("status", "").lower() != status:
            continue
        if language and c.get("preferred_language", "").lower() != language:
            continue
        if city and c.get("city", "").lower() != city:
            continue
        if client_type and c.get("client_type", "").lower() != client_type:
            continue
        if q:
            hay = " ".join([
                c.get("client_id", ""),
                c.get("company", ""),
                c.get("contact_person", ""),
                c.get("called_as", ""),
                c.get("city", ""),
                c.get("area", ""),
                c.get("products_of_interest", ""),
                c.get("open_note", ""),
                c.get("phone", ""),
            ]).lower()
            if q not in hay:
                continue
        stats = vmap.get(c["client_id"], {"logged_visit_count": 0, "latest_logged_visit": ""})
        entry = dict(c)
        entry.update(stats)
        results.append(entry)

    # Distinct filter options derived strictly from actual dataset
    cities = sorted({c.get("city") for c in clients if c.get("city")})
    statuses = sorted({c.get("status") for c in clients if c.get("status")})
    languages = sorted({c.get("preferred_language") for c in clients if c.get("preferred_language")})
    types = sorted({c.get("client_type") for c in clients if c.get("client_type")})

    return jsonify({
        "clients": results,
        "total": len(results),
        "filters": {
            "cities": cities,
            "statuses": statuses,
            "languages": languages,
            "client_types": types,
        },
        "products": repo.products,
    })


@clients_bp.route("/<string:client_id>", methods=["GET"])
def get_client_detail(client_id):
    db = get_db()
    repo = current_app.dataset_repo
    client = repo.get_merged_client(client_id, db)
    if not client:
        return jsonify({"error": f"Client '{client_id}' not found in dataset."}), 404

    original = repo.clients_by_id.get(client["client_id"], {})
    visit_rows = db.execute(
        "SELECT * FROM visits WHERE UPPER(client_id) = UPPER(?) ORDER BY visit_date DESC, id DESC",
        (client["client_id"],),
    ).fetchall()

    visits = []
    for r in visit_rows:
        item = dict(r)
        for k, t in (
            ("requirements_json", "requirements"),
            ("concerns_json", "concerns"),
            ("matched_products_json", "matched_products"),
            ("match_candidates_json", "match_candidates"),
        ):
            try:
                item[t] = json.loads(item.pop(k, "[]") or "[]")
            except Exception:
                item[t] = []
        item["is_ambiguous"] = bool(item.get("is_ambiguous"))
        visits.append(item)

    return jsonify({
        "client": client,
        "original_record": original,
        "visits": visits,
    })


@clients_bp.route("/match", methods=["POST"])
def match_customer_endpoint():
    payload = request.get_json(silent=True) or {}
    query = (payload.get("query") or "").strip()
    context_text = (payload.get("context") or "").strip()
    if not query:
        return jsonify({"error": "query is required."}), 400

    db = get_db()
    clients = current_app.dataset_repo.get_merged_clients(db)
    result = match_client(query, clients, context_text=context_text)
    return jsonify(result)


@clients_bp.route("/<string:client_id>/override", methods=["PUT"])
@admin_required
def save_client_override(client_id):
    """Store manual corrections in SQLite without altering the original Excel dataset."""
    db = get_db()
    repo = current_app.dataset_repo
    cid = client_id.strip().upper()
    if cid not in repo.clients_by_id:
        return jsonify({"error": f"Client '{cid}' does not exist in the master dataset."}), 404

    payload = request.get_json(silent=True) or {}
    if not isinstance(payload, dict):
        return jsonify({"error": "JSON body required."}), 400

    orig = repo.clients_by_id[cid]
    existing = db.execute("SELECT * FROM client_overrides WHERE client_id = ?", (cid,)).fetchone()
    values = {}
    for field in EDITABLE_CLIENT_FIELDS:
        if field in payload:
            values[field] = str(payload[field] if payload[field] is not None else "").strip()
        elif existing is not None:
            values[field] = existing[field]
        else:
            values[field] = orig.get(field, "")

    # Basic validation for email/status
    if values["status"] and values["status"] not in {"Active", "Dormant", "Prospect"}:
        return jsonify({"error": "status must be Active, Dormant, or Prospect."}), 400

    cols = ", ".join(EDITABLE_CLIENT_FIELDS)
    placeholders = ", ".join(["?"] * len(EDITABLE_CLIENT_FIELDS))
    updates = ", ".join(f"{f} = excluded.{f}" for f in EDITABLE_CLIENT_FIELDS)

    db.execute(
        f"INSERT INTO client_overrides (client_id, {cols}, updated_at) "
        f"VALUES (?, {placeholders}, datetime('now')) "
        f"ON CONFLICT(client_id) DO UPDATE SET {updates}, updated_at = datetime('now')",
        [cid] + [values[f] for f in EDITABLE_CLIENT_FIELDS],
    )
    db.commit()

    merged = repo.get_merged_client(cid, db)
    return jsonify({
        "message": "Manual correction saved to application database. Original Excel dataset was not modified.",
        "client": merged,
    })


@clients_bp.route("/<string:client_id>/override", methods=["DELETE"])
@admin_required
def reset_client_override(client_id):
    db = get_db()
    cid = client_id.strip().upper()
    db.execute("DELETE FROM client_overrides WHERE client_id = ?", (cid,))
    db.commit()
    merged = current_app.dataset_repo.get_merged_client(cid, db)
    if not merged:
        return jsonify({"error": f"Client '{cid}' not found."}), 404
    return jsonify({"message": "Reverted to original master dataset values.", "client": merged})
