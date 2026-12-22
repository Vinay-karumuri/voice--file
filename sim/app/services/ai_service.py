"""Dual-provider AI integration supporting OpenAI (Whisper + LLM) and Google Gemini.

All API keys are read strictly from Flask config / environment variables.
Never fabricates transcripts, extracted fields, or follow-up drafts when an API
key is missing or an upstream request fails.
"""

from __future__ import annotations

import base64
import json
import mimetypes
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from flask import current_app
from openai import OpenAI, OpenAIError


class AIServiceError(Exception):
    """Structured error surfaced cleanly to Flask API responses."""

    def __init__(self, message: str, status_code: int = 502, error_code: str = "AI_ERROR"):
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.error_code = error_code


MIME_MAP = {
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".m4a": "audio/mp4",
    ".mp4": "audio/mp4",
    ".mpeg": "audio/mpeg",
    ".mpga": "audio/mpeg",
    ".webm": "audio/webm",
    ".ogg": "audio/ogg",
    ".oga": "audio/ogg",
    ".flac": "audio/flac",
    ".aac": "audio/aac",
}


def _looks_like_gemini_key(key: str) -> bool:
    k = (key or "").strip()
    return k.startswith("AQ.") or k.startswith("AIza")


def resolve_stt_provider() -> tuple[str, str]:
    """Return (provider, api_key) where provider is 'gemini', 'openai', or 'none'."""
    mode = (current_app.config.get("AI_PROVIDER") or "auto").lower()
    gemini_key = (current_app.config.get("GEMINI_API_KEY") or "").strip()
    stt_key = (current_app.config.get("STT_API_KEY") or "").strip()
    openai_key = (current_app.config.get("OPENAI_API_KEY") or "").strip()

    if mode == "gemini":
        key = gemini_key or (openai_key if _looks_like_gemini_key(openai_key) else "") or stt_key
        return ("gemini", key) if key else ("none", "")
    if mode == "openai":
        return ("openai", stt_key or openai_key) if (stt_key or openai_key) else ("none", "")

    # Auto-detect
    if gemini_key:
        return ("gemini", gemini_key)
    if _looks_like_gemini_key(stt_key):
        return ("gemini", stt_key)
    if _looks_like_gemini_key(openai_key):
        return ("gemini", openai_key)
    if stt_key:
        return ("openai", stt_key)
    if openai_key:
        return ("openai", openai_key)
    return ("none", "")


def resolve_llm_provider() -> tuple[str, str]:
    """Return (provider, api_key) where provider is 'gemini', 'openai', or 'none'."""
    mode = (current_app.config.get("AI_PROVIDER") or "auto").lower()
    gemini_key = (current_app.config.get("GEMINI_API_KEY") or "").strip()
    llm_key = (current_app.config.get("LLM_API_KEY") or "").strip()
    openai_key = (current_app.config.get("OPENAI_API_KEY") or "").strip()

    if mode == "gemini":
        key = gemini_key or (openai_key if _looks_like_gemini_key(openai_key) else "") or llm_key
        return ("gemini", key) if key else ("none", "")
    if mode == "openai":
        return ("openai", llm_key or openai_key) if (llm_key or openai_key) else ("none", "")

    # Auto-detect
    if gemini_key:
        return ("gemini", gemini_key)
    if _looks_like_gemini_key(llm_key):
        return ("gemini", llm_key)
    if _looks_like_gemini_key(openai_key):
        return ("gemini", openai_key)
    if llm_key:
        return ("openai", llm_key)
    if openai_key:
        return ("openai", openai_key)
    return ("none", "")


def get_provider_status() -> dict[str, Any]:
    stt_provider, stt_key = resolve_stt_provider()
    llm_provider, llm_key = resolve_llm_provider()
    return {
        "stt_configured": bool(stt_key),
        "stt_provider": stt_provider,
        "whisper_model": (
            current_app.config.get("GEMINI_STT_MODEL", "gemini-3.5-flash-lite")
            if stt_provider == "gemini"
            else current_app.config.get("WHISPER_MODEL", "whisper-1")
        ),
        "llm_configured": bool(llm_key),
        "llm_provider": llm_provider,
        "llm_model": (
            current_app.config.get("GEMINI_MODEL", "gemini-3.5-flash-lite")
            if llm_provider == "gemini"
            else current_app.config.get("LLM_MODEL", "gpt-4o-mini")
        ),
    }


def _call_gemini(
    api_key: str,
    model: str,
    payload: dict[str, Any],
    error_code: str = "GEMINI_API_ERROR",
) -> str:
    base_url = (
        current_app.config.get("GEMINI_BASE_URL")
        or "https://generativelanguage.googleapis.com/v1beta"
    ).rstrip("/")
    url = f"{base_url}/models/{model}:generateContent"
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "x-goog-api-key": api_key,
        },
    )
    timeout = current_app.config.get("REQUEST_TIMEOUT_SECONDS", 90)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        body = ""
        try:
            body = exc.read().decode("utf-8", errors="ignore")
            err_json = json.loads(body)
            detail = err_json.get("error", {}).get("message", body[:300])
        except Exception:
            detail = body[:300] or str(exc)
        raise AIServiceError(
            f"Gemini API error ({exc.code}): {detail}",
            status_code=502 if exc.code >= 500 else 502,
            error_code=error_code,
        ) from exc
    except Exception as exc:
        raise AIServiceError(
            f"Gemini API request failed: {exc}",
            status_code=502,
            error_code=error_code,
        ) from exc

    try:
        parsed = json.loads(raw)
        candidates = parsed.get("candidates") or []
        if not candidates:
            raise AIServiceError(
                "Gemini API returned no response candidates.",
                status_code=502,
                error_code=error_code,
            )
        parts = candidates[0].get("content", {}).get("parts") or []
        text = "".join(p.get("text", "") for p in parts if isinstance(p, dict)).strip()
        if not text:
            raise AIServiceError(
                "Gemini API returned empty content.",
                status_code=502,
                error_code=error_code,
            )
        return text
    except AIServiceError:
        raise
    except Exception as exc:
        raise AIServiceError(
            f"Failed to parse Gemini response: {exc}",
            status_code=502,
            error_code=error_code,
        ) from exc


def _build_openai_stt_client(api_key: str) -> OpenAI:
    kwargs: dict[str, Any] = {
        "api_key": api_key,
        "timeout": current_app.config.get("REQUEST_TIMEOUT_SECONDS", 90),
    }
    base_url = current_app.config.get("STT_BASE_URL")
    if base_url:
        kwargs["base_url"] = base_url
    return OpenAI(**kwargs)


def _build_openai_llm_client(api_key: str) -> OpenAI:
    kwargs: dict[str, Any] = {
        "api_key": api_key,
        "timeout": current_app.config.get("REQUEST_TIMEOUT_SECONDS", 90),
    }
    base_url = current_app.config.get("LLM_BASE_URL")
    if base_url:
        kwargs["base_url"] = base_url
    return OpenAI(**kwargs)


def _build_whisper_prompt(clients: list[dict[str, Any]], products: list[str]) -> str:
    """Short multilingual domain vocabulary hint so STT preserves client & product names."""
    parts = [
        "Field sales visit note in English, Telugu, Hindi, or mixed code-switched speech.",
        "Products: " + ", ".join(products[:10]) + ".",
    ]
    sample_names = [c.get("called_as") or c.get("company", "") for c in clients[:18]]
    sample_names = [n for n in sample_names if n]
    if sample_names:
        parts.append("Clients include: " + ", ".join(sample_names) + ".")
    return " ".join(parts)[:800]


def _safe_json_loads(raw_content: str) -> dict[str, Any]:
    text = (raw_content or "").strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise AIServiceError(
            "LLM returned invalid JSON. Please try again.",
            status_code=502,
            error_code="LLM_INVALID_JSON",
        ) from exc
    if not isinstance(data, dict):
        raise AIServiceError("LLM response must be a JSON object.", status_code=502, error_code="LLM_INVALID_SHAPE")
    return data


def transcribe_audio(
    audio_path: Path,
    clients: list[dict[str, Any]],
    products: list[str],
    language_hint: str | None = None,
) -> dict[str, Any]:
    """Transcribe an audio file using Gemini Audio or OpenAI Whisper API."""
    if not audio_path.exists() or audio_path.stat().st_size == 0:
        raise AIServiceError(
            "Audio file is missing or empty.",
            status_code=400,
            error_code="INVALID_AUDIO",
        )

    provider, api_key = resolve_stt_provider()
    if provider == "none" or not api_key:
        raise AIServiceError(
            "Speech-to-Text API key is not configured. Set OPENAI_API_KEY (Whisper) or GEMINI_API_KEY in your .env file and restart the server.",
            status_code=503,
            error_code="STT_API_KEY_MISSING",
        )

    vocab_hint = _build_whisper_prompt(clients, products)

    if provider == "gemini":
        size_mb = audio_path.stat().st_size / (1024 * 1024)
        if size_mb > 18:
            raise AIServiceError(
                "Audio file is larger than 18 MB for inline Gemini transcription. Please upload a shorter clip or configure OpenAI Whisper.",
                status_code=413,
                error_code="AUDIO_TOO_LARGE",
            )
        ext = audio_path.suffix.lower()
        mime_type = MIME_MAP.get(ext) or mimetypes.guess_type(str(audio_path))[0] or "audio/webm"
        encoded = base64.b64encode(audio_path.read_bytes()).decode("ascii")
        model = current_app.config.get("GEMINI_STT_MODEL") or current_app.config.get("GEMINI_MODEL", "gemini-3.5-flash-lite")

        lang_clause = (
            f"Expected language hint: {language_hint}."
            if language_hint and language_hint.lower() in {"en", "te", "hi"}
            else "The speech may be in English, Telugu, Hindi, or mixed code-switched speech."
        )
        prompt = (
            "Transcribe this field sales audio recording accurately verbatim. "
            f"{lang_clause} Preserve proper names, product terms, and mixed-language phrasing accurately. "
            f"Domain vocabulary hint: {vocab_hint}\n"
            "If the audio has no intelligible speech or is only silence/noise, return transcript as empty string.\n"
            'Return strictly valid JSON: {"transcript": "string", "detected_language": "string"}'
        )
        payload = {
            "contents": [{
                "parts": [
                    {"text": prompt},
                    {"inlineData": {"mimeType": mime_type, "data": encoded}},
                ]
            }],
            "generationConfig": {
                "temperature": 0.0,
                "responseMimeType": "application/json",
            },
        }
        raw_text = _call_gemini(api_key, model, payload, error_code="GEMINI_STT_ERROR")
        parsed = _safe_json_loads(raw_text)
        transcript = str(parsed.get("transcript") or "").strip()
        detected_lang = str(parsed.get("detected_language") or language_hint or "auto").strip()
        if not transcript:
            raise AIServiceError(
                "No intelligible speech could be transcribed from this audio. Please record or upload clearer audio.",
                status_code=422,
                error_code="EMPTY_TRANSCRIPT",
            )
        return {"transcript": transcript, "detected_language": detected_lang, "model": model}

    # OpenAI Whisper path
    client = _build_openai_stt_client(api_key)
    model = current_app.config.get("WHISPER_MODEL", "whisper-1")
    params: dict[str, Any] = {"model": model, "prompt": vocab_hint}
    if model == "whisper-1":
        params["response_format"] = "verbose_json"
    if language_hint and language_hint.lower() in {"en", "te", "hi"}:
        params["language"] = language_hint.lower()

    try:
        with open(audio_path, "rb") as f:
            params["file"] = f
            response = client.audio.transcriptions.create(**params)
    except OpenAIError as exc:
        raise AIServiceError(
            f"Whisper API transcription failed: {exc}",
            status_code=502,
            error_code="WHISPER_API_ERROR",
        ) from exc
    except Exception as exc:
        raise AIServiceError(
            f"Failed to read or transcribe audio file: {exc}",
            status_code=500,
            error_code="AUDIO_PROCESSING_ERROR",
        ) from exc

    transcript = getattr(response, "text", None) or (response.get("text") if isinstance(response, dict) else "")
    detected_lang = getattr(response, "language", None) or (response.get("language") if isinstance(response, dict) else "") or (language_hint or "auto")
    transcript = (transcript or "").strip()

    if not transcript:
        raise AIServiceError(
            "No intelligible speech could be transcribed from this audio. Please record or upload clearer audio.",
            status_code=422,
            error_code="EMPTY_TRANSCRIPT",
        )

    return {"transcript": transcript, "detected_language": str(detected_lang), "model": model}


def extract_visits_from_transcript(
    transcript: str,
    clients: list[dict[str, Any]],
    products: list[str],
    reference_date: str,
) -> dict[str, Any]:
    """Use the real LLM API (Gemini or OpenAI) to extract 1 or more structured visit records."""
    text = (transcript or "").strip()
    if len(text) < 5:
        raise AIServiceError(
            "Transcript is too short or unclear to extract visit details.",
            status_code=422,
            error_code="TRANSCRIPT_TOO_SHORT",
        )

    provider, api_key = resolve_llm_provider()
    if provider == "none" or not api_key:
        raise AIServiceError(
            "LLM API key is not configured. Set OPENAI_API_KEY or GEMINI_API_KEY in your .env file and restart the server.",
            status_code=503,
            error_code="LLM_API_KEY_MISSING",
        )

    compact_clients = [
        {
            "client_id": c["client_id"],
            "company": c["company"],
            "contact_person": c["contact_person"],
            "called_as": c["called_as"],
            "city": c["city"],
            "area": c["area"],
        }
        for c in clients
    ]

    system_prompt = (
        "You are an expert B2B field sales & support data extraction assistant. "
        "You understand English, Telugu (including Telugu script and Romanized Tanglish), Hindi (Devanagari and Hinglish), "
        "and mixed-language code-switched speech.\n\n"
        f"REFERENCE DATE (today): {reference_date}.\n"
        "Strict rules:\n"
        "1. Extract ONLY facts explicitly stated in the transcript. NEVER invent names, dates, concerns, prices, or actions.\n"
        "2. If MULTIPLE customers are discussed in one transcript, create a SEPARATE object in the 'visits' array for EACH customer.\n"
        "3. If a spoken name is ambiguous (e.g., 'Sharma ji' or 'Srinivas'), keep the spoken name as customer_name and leave client_id blank unless the company/area/city clearly identifies one record.\n"
        "4. If the transcript is unintelligible, unrelated to a customer visit, or contains no clear customer/visit details, set 'audio_quality': 'unclear' and explain in 'quality_note', returning an empty 'visits' list.\n"
        "5. summary must be concise, MAXIMUM TWO sentences, written in clear English.\n"
        "6. mood must be strictly one of: positive, neutral, at_risk, unclear.\n"
        "7. concerns must be a list of ONLY concerns explicitly stated (empty list [] if none).\n"
        "8. requirements must be a list of ONLY requirements/requests explicitly stated (empty list [] if none).\n"
        "9. follow_up_date: if NO follow-up date is mentioned, output empty string \"\". "
        "If a relative date like 'next Friday' or 'tomorrow' is mentioned, calculate strictly from REFERENCE DATE "
        "(where 'next <weekday>' is the first such weekday strictly AFTER the reference date) and ALSO include the raw spoken phrase in 'follow_up_phrase'.\n"
        "10. visit_date: use REFERENCE DATE unless another visit date was explicitly stated.\n"
        "11. Include 'transcript_excerpt' containing the portion of the transcript relevant to that customer.\n"
        "12. Output strictly valid JSON matching this schema:\n"
        "{\n"
        '  "audio_quality": "clear" | "partial" | "unclear",\n'
        '  "quality_note": "string",\n'
        '  "source_language": "string (e.g., English, Telugu, Hindi, Telugu-English mixed)",\n'
        '  "visits": [\n'
        "    {\n"
        '      "customer_name": "string as spoken",\n'
        '      "client_id": "CL### only if unambiguous from master list, else empty string",\n'
        '      "location_hint": "city or area if mentioned, else empty string",\n'
        '      "visit_date": "YYYY-MM-DD",\n'
        '      "summary": "max 2 sentences",\n'
        '      "requirements": ["..."],\n'
        '      "concerns": ["..."],\n'
        '      "products_mentioned": ["..."],\n'
        '      "next_action": "string or empty",\n'
        '      "follow_up_date": "YYYY-MM-DD or empty string",\n'
        '      "follow_up_phrase": "raw spoken date phrase or empty string",\n'
        '      "mood": "positive|neutral|at_risk|unclear",\n'
        '      "transcript_excerpt": "string"\n'
        "    }\n"
        "  ]\n"
        "}"
    )

    user_prompt = (
        f"MASTER PRODUCTS: {json.dumps(products, ensure_ascii=False)}\n\n"
        f"MASTER CLIENTS (for reference only; do not guess if ambiguous):\n"
        f"{json.dumps(compact_clients, ensure_ascii=False)}\n\n"
        f"TRANSCRIPT:\n{text}"
    )

    if provider == "gemini":
        model = current_app.config.get("GEMINI_MODEL", "gemini-3.5-flash-lite")
        payload = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"parts": [{"text": user_prompt}]}],
            "generationConfig": {
                "temperature": 0.0,
                "responseMimeType": "application/json",
            },
        }
        raw_content = _call_gemini(api_key, model, payload, error_code="GEMINI_LLM_ERROR")
    else:
        llm = _build_openai_llm_client(api_key)
        model = current_app.config.get("LLM_MODEL", "gpt-4o-mini")
        try:
            completion = llm.chat.completions.create(
                model=model,
                temperature=0.0,
                response_format={"type": "json_object"},
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
            )
        except OpenAIError as exc:
            raise AIServiceError(
                f"LLM extraction failed: {exc}",
                status_code=502,
                error_code="LLM_API_ERROR",
            ) from exc
        raw_content = completion.choices[0].message.content or "{}"

    parsed = _safe_json_loads(raw_content)
    if not isinstance(parsed.get("visits"), list):
        parsed["visits"] = []
    parsed.setdefault("audio_quality", "clear" if parsed["visits"] else "unclear")
    parsed.setdefault("quality_note", "")
    parsed.setdefault("source_language", "")
    parsed["model"] = model
    return parsed


def generate_follow_up_draft(
    visit: dict[str, Any],
    client_record: dict[str, Any] | None,
    channel: str,
    language: str,
) -> dict[str, Any]:
    """Generate an editable WhatsApp or Email draft strictly grounded in visit & dataset facts."""
    provider, api_key = resolve_llm_provider()
    if provider == "none" or not api_key:
        raise AIServiceError(
            "LLM API key is not configured. Set OPENAI_API_KEY or GEMINI_API_KEY in your .env file and restart the server.",
            status_code=503,
            error_code="LLM_API_KEY_MISSING",
        )

    facts: dict[str, Any] = {
        "client_name": visit.get("client_name", ""),
        "visit_date": visit.get("visit_date", ""),
        "summary": visit.get("summary", ""),
        "requirements": visit.get("requirements", []),
        "concerns": visit.get("concerns", []),
        "matched_products": visit.get("matched_products", []),
        "next_action": visit.get("next_action", ""),
        "follow_up_date": visit.get("follow_up_date", ""),
        "mood": visit.get("mood", "unclear"),
        "transcript": visit.get("transcript", ""),
    }

    dataset_context: dict[str, Any] = {}
    if client_record:
        dataset_context = {
            "client_id": client_record.get("client_id", ""),
            "company": client_record.get("company", ""),
            "contact_person": client_record.get("contact_person", ""),
            "called_as": client_record.get("called_as", ""),
            "city": client_record.get("city", ""),
            "area": client_record.get("area", ""),
            "preferred_language": client_record.get("preferred_language", ""),
            "products_of_interest": client_record.get("products_of_interest", ""),
            "open_note": client_record.get("open_note", ""),
        }

    lang_instruction = (
        "Write the entire draft in natural, polite, professional Telugu (using Telugu script). "
        "Keep product names/technical terms clear."
        if language == "telugu"
        else "Write the entire draft in clear, polite, professional English."
    )
    channel_instruction = (
        "Format as a concise WhatsApp message (no formal email header, brief greeting, clear bullets only if helpful, short sign-off). Return subject as empty string."
        if channel == "whatsapp"
        else "Format as a professional business email with a concise subject line and clear body."
    )

    system_prompt = (
        "You draft customer follow-up messages for a field sales representative.\n"
        "STRICT GROUNDING RULES:\n"
        "1. Use ONLY information explicitly present in the provided VISIT FACTS and MASTER CLIENT RECORD.\n"
        "2. Do NOT invent prices, discounts, delivery dates, phone numbers, email addresses, order numbers, or commitments.\n"
        "3. If follow_up_date is blank, do NOT mention any date.\n"
        "4. Acknowledge concerns or requirements honestly if present; do not make unauthorized promises.\n"
        f"5. {lang_instruction}\n"
        f"6. {channel_instruction}\n"
        "7. Return strictly valid JSON with keys: "
        '{"subject": "string", "body": "string", "grounded_facts": ["short list of facts actually used"]}.'
    )

    user_prompt = (
        f"CHANNEL: {channel}\nLANGUAGE: {language}\n\n"
        f"VISIT FACTS:\n{json.dumps(facts, ensure_ascii=False)}\n\n"
        f"MASTER CLIENT RECORD:\n{json.dumps(dataset_context, ensure_ascii=False)}"
    )

    if provider == "gemini":
        model = current_app.config.get("GEMINI_MODEL", "gemini-3.5-flash-lite")
        payload = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"parts": [{"text": user_prompt}]}],
            "generationConfig": {
                "temperature": 0.2,
                "responseMimeType": "application/json",
            },
        }
        raw_content = _call_gemini(api_key, model, payload, error_code="GEMINI_LLM_ERROR")
    else:
        llm = _build_openai_llm_client(api_key)
        model = current_app.config.get("LLM_MODEL", "gpt-4o-mini")
        try:
            completion = llm.chat.completions.create(
                model=model,
                temperature=0.2,
                response_format={"type": "json_object"},
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
            )
        except OpenAIError as exc:
            raise AIServiceError(
                f"Follow-up draft generation failed: {exc}",
                status_code=502,
                error_code="LLM_API_ERROR",
            ) from exc
        raw_content = completion.choices[0].message.content or "{}"

    parsed = _safe_json_loads(raw_content)
    body = str(parsed.get("body") or "").strip()
    if not body:
        raise AIServiceError("Draft generation returned an empty message.", status_code=502, error_code="EMPTY_DRAFT")

    return {
        "subject": str(parsed.get("subject") or "").strip() if channel == "email" else "",
        "body": body,
        "grounded_facts": parsed.get("grounded_facts") if isinstance(parsed.get("grounded_facts"), list) else [],
        "model": model,
    }
