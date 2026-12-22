"""Comprehensive automated tests for Voice-First Field Sales and Support Logger.

Covers every required scenario:
1. Exact T2 Data Excel loading (28 clients, 10 products, 8 visit log fields, serial dates).
2. Customer matching:
   - Exact & called_as matches present in dataset
   - Ambiguous names (Sharma ji, Srinivas)
   - Context disambiguation (Sharma ji + Begum Bazaar -> CL002)
   - Unmatched / NEW customer not in dataset
3. Relative date resolution anchored to Tuesday, 22 December 2026:
   - "next Friday", "next Tuesday", "tomorrow", "day after tomorrow", missing/blank date
4. Multi-customer extraction normalization in one recording (using mocked external LLM transport only).
5. Telugu-English mixed speech normalization & Telugu/English draft validation.
6. Incorrect/empty/unsupported audio rejection & honest 503 when API keys are unconfigured.
7. Full SQLite CRUD persistence across app restarts, manual client correction override (non-destructive),
   duplicate avoidance via canonical linking, and follow-up status management.
"""

from __future__ import annotations

import hashlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import create_app
from app.services.client_matcher import match_client, match_products
from app.services.date_resolver import resolve_date_phrase
from app.services.validation import normalize_extracted_visit


DATASET_COPY = ROOT / "data" / "Hackathon_Master_Data.xlsx"
EXPECTED_SHA256 = "4E3039AAAFF51CD5B49E8A6B58C5B57C4E0918383B42424D63B010B254CFB5DF"


class FieldSalesLoggerTestCase(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        tmp_path = Path(self.tmpdir.name)
        self.db_path = tmp_path / "test_app.db"
        self.upload_dir = tmp_path / "uploads"
        self.app = create_app(test_config={
            "TESTING": True,
            "DATASET_PATH": DATASET_COPY,
            "DATABASE_PATH": self.db_path,
            "UPLOAD_FOLDER": self.upload_dir,
            "REFERENCE_DATE": "2026-12-22",
            "OPENAI_API_KEY": "",
            "STT_API_KEY": "",
            "LLM_API_KEY": "",
            "GEMINI_API_KEY": "",
            "AUTH_REQUIRED": True,
            "ADMIN_USERNAME": "admin",
            "ADMIN_PASSWORD": "test-admin-password",
            "USER_USERNAME": "user",
            "USER_PASSWORD": "test-user-password",
        })
        self.client = self.app.test_client()
        self.login_as("admin", "test-admin-password", "admin")

    def login_as(self, username, password, role, client=None):
        c = client or self.client
        return c.post("/api/auth/login", json={
            "username": username,
            "password": password,
            "role": role,
        })

    def tearDown(self):
        self.tmpdir.cleanup()

    # 1. Dataset integrity & parsing
    def test_dataset_parsed_and_unmodified(self):
        digest = hashlib.sha256(DATASET_COPY.read_bytes()).hexdigest().upper()
        self.assertEqual(digest, EXPECTED_SHA256, "Dataset workbook checksum changed!")

        resp = self.client.get("/api/dataset/summary")
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertEqual(data["client_count"], 28)
        self.assertEqual(len(data["products"]), 10)
        self.assertEqual(len(data["visit_log_fields"]), 8)
        self.assertIn("T2 Data", data["sheet_names"])
        self.assertIn("OPC 53 Cement", data["products"])

        cl1 = self.client.get("/api/clients/CL001").get_json()["client"]
        self.assertEqual(cl1["company"], "Sharma Constructions")
        self.assertEqual(cl1["called_as"], "Sharma ji")
        self.assertEqual(cl1["last_visit_date"], "2026-11-27")

    # 2. Honest empty dashboard & zero fake visits
    def test_dashboard_starts_clean_with_real_client_stats(self):
        resp = self.client.get("/api/dashboard")
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertEqual(data["visits"]["total"], 0)
        self.assertEqual(data["customers"]["total_master_clients"], 28)
        self.assertEqual(data["customers"]["total_products"], 10)
        self.assertEqual(data["recent_visits"], [])
        self.assertEqual(sum(data["customers"]["status_breakdown"].values()), 28)
        self.assertEqual(sum(data["customers"]["language_breakdown"].values()), 28)

    # 3. Relative date resolution (Reference: Tuesday, 22 Dec 2026)
    def test_relative_date_resolution(self):
        ref = "2026-12-22"  # Tuesday
        self.assertEqual(resolve_date_phrase("next Wednesday", ref), "2026-12-23")
        self.assertEqual(resolve_date_phrase("next Friday", ref), "2026-12-25")
        self.assertEqual(resolve_date_phrase("next Monday", ref), "2026-12-28")
        self.assertEqual(resolve_date_phrase("next Tuesday", ref), "2026-12-29")  # strictly AFTER ref!
        self.assertEqual(resolve_date_phrase("tomorrow", ref), "2026-12-23")
        self.assertEqual(resolve_date_phrase("repu", ref), "2026-12-23")
        self.assertEqual(resolve_date_phrase("day after tomorrow", ref), "2026-12-24")
        self.assertEqual(resolve_date_phrase("in 5 days", ref), "2026-12-27")
        self.assertEqual(resolve_date_phrase("28 Dec 2026", ref), "2026-12-28")
        self.assertEqual(resolve_date_phrase("", ref), "")
        self.assertEqual(resolve_date_phrase("not mentioned", ref), "")
        self.assertEqual(resolve_date_phrase("maybe someday", ref), "")

    # 4. Customer matching scenarios
    def test_customer_matching_exact_ambiguous_and_unmatched(self):
        clients = self.app.dataset_repo.clients

        # Exact company match in dataset
        r1 = match_client("Kaveri Infrastructure", clients)
        self.assertEqual(r1["match_status"], "matched")
        self.assertEqual(r1["client_id"], "CL021")

        # Informal called_as match
        r2 = match_client("Paaji", clients)
        self.assertEqual(r2["match_status"], "matched")
        self.assertEqual(r2["client_id"], "CL022")

        # Ambiguous surname without location context
        r3 = match_client("Sharma", clients)
        self.assertEqual(r3["match_status"], "ambiguous")
        self.assertTrue(r3["is_ambiguous"])
        self.assertEqual(r3["client_id"], "NEW")
        cand_ids = {c["client_id"] for c in r3["candidates"]}
        self.assertTrue({"CL001", "CL002"}.issubset(cand_ids))

        # Disambiguated using area context
        r4 = match_client("Sharma", clients, context_text="Visited him at Begum Bazaar about roofing sheets.")
        self.assertEqual(r4["match_status"], "matched")
        self.assertEqual(r4["client_id"], "CL002")

        # Ambiguous Telugu name (K. Srinivas Reddy CL003 vs P. Srinivas CL023)
        r5 = match_client("Srinivas", clients)
        self.assertEqual(r5["match_status"], "ambiguous")
        self.assertTrue({"CL003", "CL023"}.issubset({c["client_id"] for c in r5["candidates"]}))

        # Unmatched customer NOT in dataset
        r6 = match_client("Zenith Solar Works", clients)
        self.assertEqual(r6["match_status"], "unmatched")
        self.assertEqual(r6["client_id"], "NEW")
        self.assertFalse(r6["is_ambiguous"])

    # 5. Multiple customers in one recording + Telugu-English mixed + missing follow-up date
    def test_multi_customer_telugu_english_extraction_and_normalization(self):
        fake_llm_output = {
            "audio_quality": "clear",
            "quality_note": "",
            "source_language": "Telugu-English mixed",
            "visits": [
                {
                    "customer_name": "Mahender anna",
                    "client_id": "",
                    "location_hint": "Hanamkonda",
                    "visit_date": "2026-12-22",
                    "summary": "Met Mahender anna regarding OPC 53 Cement order. He expressed concern about late delivery. Follow up requested next Monday.",
                    "requirements": ["200 bags OPC 53 Cement"],
                    "concerns": ["Late delivery on previous order"],
                    "products_mentioned": ["OPC 53 Cement"],
                    "next_action": "Confirm dispatch schedule and call back",
                    "follow_up_date": "next Monday",
                    "follow_up_phrase": "next Monday",
                    "mood": "at_risk",
                    "transcript_excerpt": "Hanamkonda lo Mahender anna kalisanu. OPC 53 Cement 200 bags kavali, kani late delivery gurinchi upset unnaru. Next Monday call cheyamannaru.",
                },
                {
                    "customer_name": "Deccan Granite Traders",
                    "client_id": "",
                    "location_hint": "",
                    "visit_date": "2026-12-22",
                    "summary": "Spoke with new prospect Deccan Granite Traders about AAC Blocks. No follow-up date was agreed upon.",
                    "requirements": ["Sample quote for AAC Blocks"],
                    "concerns": [],
                    "products_mentioned": ["AAC Blocks"],
                    "next_action": "Prepare quotation",
                    "follow_up_date": "",
                    "follow_up_phrase": "",
                    "mood": "positive",
                    "transcript_excerpt": "Kotta customer Deccan Granite Traders AAC Blocks quote adigaru. Date cheppaledu.",
                },
            ],
        }

        with patch("app.routes.visits.extract_visits_from_transcript", return_value=fake_llm_output):
            resp = self.client.post("/api/visits/extract", json={
                "transcript": "Hanamkonda lo Mahender anna kalisanu ... Kotta customer Deccan Granite Traders ...",
            })
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertEqual(data["source_language"], "Telugu-English mixed")
        self.assertEqual(len(data["visits"]), 2)

        v1, v2 = data["visits"]
        # First matched to CL005, summary truncated to max 2 sentences, next Monday -> 2026-12-28
        self.assertEqual(v1["client_id"], "CL005")
        self.assertEqual(v1["client_name"], "Reddy Cement Depot")
        self.assertEqual(v1["follow_up_date"], "2026-12-28")
        self.assertEqual(v1["mood"], "at_risk")
        self.assertIn("OPC 53 Cement", v1["matched_products"])
        self.assertLessEqual(len([s for s in v1["summary"].split(".") if s.strip()]), 2)

        # Second flagged as NEW / UNMATCHED, missing follow-up date stays blank ""
        self.assertEqual(v2["client_id"], "NEW")
        self.assertEqual(v2["match_status"], "unmatched")
        self.assertEqual(v2["follow_up_date"], "")
        self.assertIn("AAC Blocks", v2["matched_products"])

        # Save both via bulk endpoint
        save_resp = self.client.post("/api/visits/bulk", json={"visits": data["visits"]})
        self.assertEqual(save_resp.status_code, 201)
        self.assertEqual(save_resp.get_json()["saved_count"], 2)

    # 6. Incorrect, empty, or unsupported audio & missing API key handling
    def test_audio_validation_and_honest_missing_key_errors(self):
        # Unsupported extension
        bad = self.client.post(
            "/api/audio/upload",
            data={"audio": (io.BytesIO(b"not audio" * 40), "notes.exe")},
            content_type="multipart/form-data",
        )
        self.assertEqual(bad.status_code, 400)

        # Empty / tiny audio file
        tiny = self.client.post(
            "/api/audio/upload",
            data={"audio": (io.BytesIO(b"123"), "empty.wav")},
            content_type="multipart/form-data",
        )
        self.assertEqual(tiny.status_code, 400)

        # Valid audio container upload succeeds & is playable
        good = self.client.post(
            "/api/audio/upload",
            data={"audio": (io.BytesIO(b"RIFF" + b"\x00" * 500), "sample.wav"), "source_type": "upload"},
            content_type="multipart/form-data",
        )
        self.assertEqual(good.status_code, 201)
        audio_info = good.get_json()
        play_resp = self.client.get(audio_info["playback_url"])
        self.assertEqual(play_resp.status_code, 200)
        play_resp.close()

        # Missing API key returns honest 503 (never fake transcripts or extractions!)
        tr = self.client.post("/api/audio/transcribe", json={"audio_file_id": audio_info["id"]})
        self.assertEqual(tr.status_code, 503)
        self.assertEqual(tr.get_json()["error_code"], "STT_API_KEY_MISSING")

        ex = self.client.post("/api/visits/extract", json={"transcript": "Met Sharma ji yesterday"})
        self.assertEqual(ex.status_code, 503)
        self.assertEqual(ex.get_json()["error_code"], "LLM_API_KEY_MISSING")

        # Verify no API key leaks via /api/config/status
        cfg = self.client.get("/api/config/status").get_json()
        self.assertFalse(cfg["stt_configured"])
        self.assertFalse(cfg["llm_configured"])
        self.assertNotIn("api_key", json.dumps(cfg).lower())

    # 7. CRUD persistence, duplicate avoidance, non-destructive client override, follow-up drafts
    def test_crud_persistence_and_client_override(self):
        # Create visit for unmatched/ambiguous name
        create_resp = self.client.post("/api/visits", json={
            "client_id": "NEW",
            "client_name": "Sharma ji",
            "visit_date": "2026-12-22",
            "summary": "Asked for updated roofing sheet quote.",
            "requirements": ["Roofing Sheets"],
            "concerns": ["Waiting on revised rate"],
            "next_action": "Send quote",
            "follow_up_date": "2026-12-24",
            "mood": "neutral",
        })
        self.assertEqual(create_resp.status_code, 201)
        vid = create_resp.get_json()["visit"]["id"]

        # Manually link to canonical CL001 -> canonicalizes client_name to avoid duplicates
        upd = self.client.put(f"/api/visits/{vid}", json={"client_id": "CL001"})
        self.assertEqual(upd.status_code, 200)
        self.assertEqual(upd.get_json()["visit"]["client_name"], "Sharma Constructions")
        self.assertEqual(upd.get_json()["visit"]["match_status"], "matched")

        # Verify persistence across a fresh Flask app instance (simulates restart/refresh)
        app2 = create_app(test_config={
            "TESTING": True,
            "DATASET_PATH": DATASET_COPY,
            "DATABASE_PATH": self.db_path,
            "UPLOAD_FOLDER": self.upload_dir,
            "REFERENCE_DATE": "2026-12-22",
            "OPENAI_API_KEY": "",
            "STT_API_KEY": "",
            "LLM_API_KEY": "",
            "GEMINI_API_KEY": "",
        })
        c2 = app2.test_client()
        self.login_as("admin", "test-admin-password", "admin", client=c2)
        listed = c2.get("/api/visits").get_json()["visits"]
        self.assertEqual(len(listed), 1)
        self.assertEqual(listed[0]["client_id"], "CL001")

        # Non-destructive manual client correction (original Excel stays intact)
        ov = c2.put("/api/clients/CL001/override", json={"phone": "+91 90000 99999"})
        self.assertEqual(ov.status_code, 200)
        self.assertEqual(ov.get_json()["client"]["phone"], "+91 90000 99999")
        self.assertTrue(ov.get_json()["client"]["has_manual_override"])

        # Revert override back to original Excel value
        rev = c2.delete("/api/clients/CL001/override")
        self.assertEqual(rev.status_code, 200)
        self.assertEqual(rev.get_json()["client"]["phone"], "+91 90000 10001")
        self.assertFalse(rev.get_json()["client"]["has_manual_override"])

        # Follow-up status update
        fu_upd = c2.patch(f"/api/followups/{vid}/status", json={"follow_up_status": "completed"})
        self.assertEqual(fu_upd.status_code, 200)
        self.assertEqual(c2.get("/api/followups?status=completed").get_json()["summary"]["completed"], 1)

        # Draft generation requires configured LLM key (honest 503)
        d_err = c2.post("/api/followups/draft", json={"visit_id": vid, "channel": "whatsapp", "language": "telugu"})
        self.assertEqual(d_err.status_code, 503)

        # Delete visit
        d_resp = c2.delete(f"/api/visits/{vid}")
        self.assertEqual(d_resp.status_code, 200)
        self.assertEqual(c2.get("/api/visits").get_json()["total"], 0)

    # 8. Draft generation never auto-sends & persists editable drafts
    def test_follow_up_draft_edit_and_never_auto_sent(self):
        v = self.client.post("/api/visits", json={
            "client_id": "CL003",
            "client_name": "Sri Venkateswara Builders",
            "visit_date": "2026-12-22",
            "summary": "Discussed Tile Adhesive supply.",
            "next_action": "Send spec sheet",
            "follow_up_date": "",
            "mood": "positive",
        }).get_json()["visit"]

        mock_draft = {
            "subject": "",
            "body": "నమస్కారం శ్రీనివాస్ గారు, Tile Adhesive వివరాలు త్వరలో పంపిస్తాము.",
            "grounded_facts": ["Tile Adhesive discussed", "Next action: Send spec sheet"],
            "model": "gpt-4o-mini",
        }
        with patch("app.routes.followups.generate_follow_up_draft", return_value=mock_draft):
            resp = self.client.post("/api/followups/draft", json={
                "visit_id": v["id"],
                "channel": "whatsapp",
                "language": "telugu",
            })
        self.assertEqual(resp.status_code, 201)
        draft = resp.get_json()["draft"]
        self.assertFalse(draft["auto_sent"])
        self.assertEqual(draft["language"], "telugu")

        # Edit draft
        edit = self.client.put(f"/api/followups/drafts/{draft['id']}", json={
            "subject": "",
            "body": draft["body"] + " ధన్యవాదాలు.",
        })
        self.assertEqual(edit.status_code, 200)
        saved = self.client.get(f"/api/followups/drafts?visit_id={v['id']}").get_json()["drafts"]
        self.assertEqual(len(saved), 1)
        self.assertIn("ధన్యవాదాలు", saved[0]["body"])

    # 9. Dual Admin / User Login & Role-Based Access Control (RBAC)
    def test_admin_and_user_login_and_rbac(self):
        anon = self.app.test_client()

        # Unauthenticated redirects / 401
        r_home = anon.get("/")
        self.assertEqual(r_home.status_code, 302)
        self.assertIn("/login", r_home.headers.get("Location", ""))
        self.assertEqual(anon.get("/api/dashboard").status_code, 401)
        self.assertEqual(anon.get("/login").status_code, 200)

        # Wrong password rejected
        bad_pw = anon.post("/api/auth/login", json={"username": "admin", "password": "wrong", "role": "admin"})
        self.assertEqual(bad_pw.status_code, 401)

        # Role mismatch rejected (admin trying user tab, user trying admin tab)
        mismatch1 = anon.post("/api/auth/login", json={"username": "admin", "password": "test-admin-password", "role": "user"})
        self.assertEqual(mismatch1.status_code, 403)
        self.assertEqual(mismatch1.get_json()["error_code"], "ROLE_MISMATCH")

        mismatch2 = anon.post("/api/auth/login", json={"username": "user", "password": "test-user-password", "role": "admin"})
        self.assertEqual(mismatch2.status_code, 403)
        self.assertEqual(mismatch2.get_json()["error_code"], "ROLE_MISMATCH")

        # User login succeeds & RBAC restricts admin-only endpoints
        user_login = anon.post("/api/auth/login", json={"username": "user", "password": "test-user-password", "role": "user"})
        self.assertEqual(user_login.status_code, 200)
        self.assertEqual(user_login.get_json()["user"]["role"], "user")
        self.assertEqual(anon.get("/").status_code, 200)
        self.assertEqual(anon.get("/api/dashboard").status_code, 200)

        # User can create a visit, but cannot delete visits, override clients, or manage users
        created = anon.post("/api/visits", json={
            "client_id": "CL001",
            "client_name": "Sharma Constructions",
            "visit_date": "2026-12-22",
            "summary": "User logged visit.",
            "mood": "positive",
        })
        self.assertEqual(created.status_code, 201)
        vid = created.get_json()["visit"]["id"]

        self.assertEqual(anon.delete(f"/api/visits/{vid}").status_code, 403)
        self.assertEqual(anon.put("/api/clients/CL001/override", json={"phone": "+91 12345 67890"}).status_code, 403)
        self.assertEqual(anon.get("/api/auth/users").status_code, 403)

        # Logout clears session
        self.assertEqual(anon.post("/api/auth/logout").status_code, 200)
        self.assertEqual(anon.get("/api/dashboard").status_code, 401)

        # Admin can manage users and delete visits
        self.assertEqual(len(self.client.get("/api/auth/users").get_json()["users"]), 2)
        new_u = self.client.post("/api/auth/users", json={
            "username": "ramesh",
            "full_name": "Ramesh Kumar",
            "password": "strongpassword",
            "role": "user",
        })
        self.assertEqual(new_u.status_code, 201)
        uid = new_u.get_json()["user"]["id"]
        self.assertEqual(self.client.patch(f"/api/auth/users/{uid}", json={"is_active": False}).status_code, 200)
        self.assertEqual(self.client.delete(f"/api/visits/{vid}").status_code, 200)

    # 10. Public User Registration (never grants admin role)
    def test_public_user_registration(self):
        anon = self.app.test_client()
        self.assertEqual(anon.get("/register").status_code, 200)

        # Password mismatch
        r_mm = anon.post("/api/auth/register", json={
            "full_name": "Kiran Rao",
            "username": "kiran.rao",
            "password": "password1",
            "confirm_password": "password2",
        })
        self.assertEqual(r_mm.status_code, 400)

        # Invalid username with spaces
        r_bad = anon.post("/api/auth/register", json={
            "full_name": "Kiran Rao",
            "username": "kiran rao",
            "password": "password1",
            "confirm_password": "password1",
        })
        self.assertEqual(r_bad.status_code, 400)

        # Valid registration (even if attacker sends role='admin', must be 'user')
        r_ok = anon.post("/api/auth/register", json={
            "full_name": "Kiran Rao",
            "username": "kiran.rao",
            "password": "StrongPassword99!",
            "confirm_password": "StrongPassword99!",
            "role": "admin",
        })
        self.assertEqual(r_ok.status_code, 201)
        self.assertEqual(r_ok.get_json()["user"]["role"], "user")

        # Duplicate rejected
        r_dup = anon.post("/api/auth/register", json={
            "full_name": "Kiran Copy",
            "username": "KIRAN.RAO",
            "password": "StrongPassword99!",
            "confirm_password": "StrongPassword99!",
        })
        self.assertEqual(r_dup.status_code, 409)

        # Cannot log in as admin, CAN log in as user
        self.assertEqual(anon.post("/api/auth/login", json={
            "username": "kiran.rao", "password": "StrongPassword99!", "role": "admin",
        }).status_code, 403)
        self.assertEqual(anon.post("/api/auth/login", json={
            "username": "kiran.rao", "password": "StrongPassword99!", "role": "user",
        }).status_code, 200)


if __name__ == "__main__":
    unittest.main(verbosity=2)
