"""Voice Mode service: Speech-to-Text (Groq Whisper + Gemini fallback) and TTS (Microsoft Edge Neural)."""

import logging
import os
import re
from pathlib import Path
from typing import Any, Dict, Optional

from fastapi import HTTPException

from app.config import settings
from app.core.security import detect_language

logger = logging.getLogger(__name__)

try:
    from groq import AsyncGroq
except ImportError:  # pragma: no cover - optional dependency fallback
    AsyncGroq = None  # type: ignore[assignment]

try:
    from google import genai
    from google.genai import types as genai_types
except ImportError:  # pragma: no cover - optional dependency fallback
    genai = None  # type: ignore[assignment]
    genai_types = None  # type: ignore[assignment]

try:
    import edge_tts
except ImportError:  # pragma: no cover - optional until pip install edge-tts
    edge_tts = None  # type: ignore[assignment]


MIN_AUDIO_BYTES = 128
MAX_TTS_CHARS = 4000

LEGAL_STT_PROMPT = (
    "Bangladesh law, Contract Act 1872, Bangladesh Labour Act 2006, "
    "Penal Code 1860, CrPC, CPC, Specific Relief Act, section, dhara, "
    "ধারা, আইন, চুক্তি, বিধি, হাইকোর্ট।"
)

ALLOWED_AUDIO_EXTENSIONS = {
    ".webm",
    ".ogg",
    ".opus",
    ".mp3",
    ".wav",
    ".m4a",
    ".mp4",
    ".mpeg",
    ".mpga",
    ".flac",
}

MIME_TO_EXT: Dict[str, str] = {
    "audio/webm": ".webm",
    "video/webm": ".webm",
    "audio/ogg": ".ogg",
    "application/ogg": ".ogg",
    "audio/opus": ".opus",
    "audio/mpeg": ".mp3",
    "audio/mp3": ".mp3",
    "audio/wav": ".wav",
    "audio/x-wav": ".wav",
    "audio/wave": ".wav",
    "audio/mp4": ".m4a",
    "audio/m4a": ".m4a",
    "audio/x-m4a": ".m4a",
    "audio/aac": ".m4a",
    "audio/flac": ".flac",
}

EXT_TO_MIME: Dict[str, str] = {
    ".webm": "audio/webm",
    ".ogg": "audio/ogg",
    ".opus": "audio/ogg",
    ".mp3": "audio/mpeg",
    ".mpga": "audio/mpeg",
    ".mpeg": "audio/mpeg",
    ".wav": "audio/wav",
    ".m4a": "audio/mp4",
    ".mp4": "audio/mp4",
    ".flac": "audio/flac",
}

ALLOWED_TTS_VOICES = {
    "bn-BD-NabanitaNeural",
    "bn-BD-PradeepNeural",
    "en-US-AriaNeural",
    "en-US-GuyNeural",
    "en-GB-SoniaNeural",
    "en-GB-RyanNeural",
}

_TTS_RATE_RE = re.compile(r"^[+-](?:[0-4]?\d|50)%$")


def _resolve_setting(name: str, fallback_env: Optional[str] = None) -> str:
    val = getattr(settings, name, None)
    if val is not None and str(val).strip():
        return str(val).strip()
    if fallback_env:
        fb = os.getenv(fallback_env)
        if fb and fb.strip():
            return fb.strip()
    return (os.getenv(name) or "").strip()


def normalize_audio_upload(
    filename: Optional[str],
    content_type: Optional[str],
) -> tuple[str, str]:
    """Validate uploaded audio filename/MIME and return `(safe_filename, clean_mime)`."""
    clean_mime = (content_type or "").split(";", 1)[0].strip().lower()
    raw_name = Path(filename or "").name.strip()
    ext = Path(raw_name).suffix.lower() if raw_name else ""

    if ext and ext not in ALLOWED_AUDIO_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported audio format '{ext}'. Supported: webm, ogg, mp3, wav, m4a, flac.",
        )

    if clean_mime and clean_mime != "application/octet-stream" and clean_mime not in MIME_TO_EXT:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported audio MIME type '{clean_mime}'.",
        )

    if not ext:
        ext = MIME_TO_EXT.get(clean_mime, ".webm")

    resolved_mime = EXT_TO_MIME.get(ext, "audio/webm")
    if clean_mime and clean_mime in MIME_TO_EXT:
        resolved_mime = "audio/webm" if clean_mime == "video/webm" else clean_mime

    groq_ext = ".ogg" if ext == ".opus" else ext
    safe_stem = re.sub(r"[^A-Za-z0-9_-]", "", Path(raw_name).stem) or "voice"
    return f"{safe_stem}{groq_ext}", resolved_mime


def normalize_stt_language(language: Optional[str]) -> Optional[str]:
    """Normalize requested STT language hint to `'bn'`, `'en'`, or `None` (auto)."""
    if language is None:
        return None
    val = language.strip().lower()
    if not val or val == "auto":
        return None
    if val in ("bn", "bengali", "bangla") or val.startswith("bn-"):
        return "bn"
    if val in ("en", "english") or val.startswith("en-"):
        return "en"
    raise HTTPException(
        status_code=400,
        detail="Unsupported language hint. Use 'auto', 'bn', or 'en'.",
    )


async def _transcribe_with_groq(
    audio_bytes: bytes,
    safe_filename: str,
    language: Optional[str],
) -> Dict[str, Any]:
    groq_key = _resolve_setting("GROQ_API_KEY")
    if not groq_key or AsyncGroq is None:
        raise RuntimeError("Groq STT client unavailable.")

    stt_model = _resolve_setting("GROQ_STT_MODEL") or "whisper-large-v3-turbo"
    kwargs: Dict[str, Any] = {
        "model": stt_model,
        "file": (safe_filename, audio_bytes),
        "response_format": "verbose_json",
        "prompt": LEGAL_STT_PROMPT,
        "temperature": 0.0,
    }
    if language:
        kwargs["language"] = language

    async with AsyncGroq(api_key=groq_key, timeout=30.0, max_retries=1) as client:
        resp = await client.audio.transcriptions.create(**kwargs)

    text = (getattr(resp, "text", None) or "").strip()
    raw_lang = (getattr(resp, "language", None) or "").strip().lower()
    return {
        "text": text,
        "provider": "groq",
        "model": stt_model,
        "raw_language": raw_lang,
    }


async def _transcribe_with_gemini(
    audio_bytes: bytes,
    mime_type: str,
    language: Optional[str],
) -> Dict[str, Any]:
    gemini_key = _resolve_setting("GEMINI_API_KEY", fallback_env="GOOGLE_API_KEY")
    if not gemini_key or genai is None or genai_types is None:
        raise RuntimeError("Gemini STT client unavailable.")

    models_to_try = []
    for candidate in (
        _resolve_setting("GEMINI_PRIMARY_MODEL") or _resolve_setting("GEMINI_MODEL") or "gemini-3.5-flash-lite",
        _resolve_setting("GEMINI_SECONDARY_MODEL") or "gemini-3-flash-preview",
    ):
        if candidate and candidate not in models_to_try:
            models_to_try.append(candidate)

    lang_instruction = (
        "The speaker is primarily using Bengali (possibly with English legal terms)."
        if language == "bn"
        else "The speaker is primarily using English (possibly with Bangladesh legal terms)."
        if language == "en"
        else "Detect whether the speaker is using Bengali, English, or mixed Banglish/English."
    )
    prompt = (
        "Transcribe the following spoken legal query accurately and verbatim. "
        f"{lang_instruction} "
        "Write Bengali speech in standard Bengali script and English words/statutes "
        "(such as Contract Act, Labour Act, Penal Code, Section numbers) accurately. "
        "Return ONLY the plain transcript text with no commentary, quotes, or markdown. "
        "If there is only silence or unintelligible noise, return an empty string."
    )

    client = genai.Client(api_key=gemini_key)
    audio_part = genai_types.Part.from_bytes(data=audio_bytes, mime_type=mime_type)
    last_exc: Optional[Exception] = None

    for model_name in models_to_try:
        try:
            response = await client.aio.models.generate_content(
                model=model_name,
                contents=[prompt, audio_part],
            )
            text = (getattr(response, "text", None) or "").strip()
            return {
                "text": text,
                "provider": "gemini",
                "model": model_name,
                "raw_language": language or "",
            }
        except Exception as exc:
            last_exc = exc
            logger.warning(f"[Voice STT] Gemini model {model_name} failed: {exc}")

    raise RuntimeError(f"All Gemini STT models failed: {last_exc}")


async def transcribe_audio(
    audio_bytes: bytes,
    *,
    filename: Optional[str] = None,
    content_type: Optional[str] = None,
    language: Optional[str] = None,
) -> Dict[str, str]:
    """
    Transcribe voice audio using Groq Whisper (`whisper-large-v3-turbo`)
    with automatic fallback to Gemini multimodal audio transcription.
    """
    if len(audio_bytes) < MIN_AUDIO_BYTES:
        raise HTTPException(status_code=400, detail="Audio recording is empty or too short.")

    safe_filename, clean_mime = normalize_audio_upload(filename, content_type)
    norm_lang = normalize_stt_language(language)

    result: Optional[Dict[str, Any]] = None
    groq_key = _resolve_setting("GROQ_API_KEY")
    gemini_key = _resolve_setting("GEMINI_API_KEY", fallback_env="GOOGLE_API_KEY")

    if groq_key and AsyncGroq is not None:
        try:
            result = await _transcribe_with_groq(audio_bytes, safe_filename, norm_lang)
        except Exception as exc:
            logger.warning(f"[Voice STT] Groq Whisper failed, attempting Gemini fallback: {exc}")

    if result is None and gemini_key and genai is not None:
        try:
            result = await _transcribe_with_gemini(audio_bytes, clean_mime, norm_lang)
        except Exception as exc:
            logger.error(f"[Voice STT] Gemini fallback failed: {exc}")

    if result is None:
        raise HTTPException(
            status_code=503,
            detail="Voice transcription service is temporarily unavailable.",
        )

    text = result["text"]
    if text:
        detected = detect_language(text)
    else:
        raw_lang = (result.get("raw_language") or "").lower()
        if raw_lang in ("bn", "bengali", "bangla"):
            detected = "bn"
        else:
            detected = norm_lang or "en"

    return {
        "text": text,
        "language": detected,
        "provider": result["provider"],
        "model": result["model"],
    }


def prepare_text_for_tts(text: str, max_chars: int = MAX_TTS_CHARS) -> str:
    """Strip Markdown/URLs from a legal answer so TTS reads natural prose."""
    if not text:
        return ""

    cleaned = text
    cleaned = re.sub(r"```[\s\S]*?```", " ", cleaned)
    cleaned = re.sub(r"`([^`]*)`", r"\1", cleaned)
    cleaned = re.sub(r"!\[([^\]]*)\]\([^)]+\)", r"\1", cleaned)
    cleaned = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", cleaned)
    cleaned = re.sub(r"https?://\S+", "", cleaned)
    cleaned = re.sub(r"(?m)^\s{0,3}#{1,6}\s*", "", cleaned)
    cleaned = re.sub(r"(?m)^\s{0,3}>\s?", "", cleaned)
    cleaned = re.sub(r"(?m)^\s*[-*•]\s+", "", cleaned)
    cleaned = re.sub(r"(?m)^\s*\|?[-:\s|]+\|?\s*$", "", cleaned)
    cleaned = cleaned.replace("|", ", ")
    cleaned = re.sub(r"(\*\*|__|\*|_|~~)", "", cleaned)
    cleaned = re.sub(r"\n{2,}", ". ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()

    if len(cleaned) > max_chars:
        truncated = cleaned[:max_chars]
        last_space = truncated.rfind(" ")
        if last_space > max_chars // 2:
            truncated = truncated[:last_space]
        cleaned = f"{truncated.rstrip(' ,;:-')}."

    return cleaned


def resolve_tts_voice(
    text: str,
    *,
    language: Optional[str] = None,
    voice: Optional[str] = None,
) -> tuple[str, str]:
    """Select an allowlisted Edge neural voice and resolved language (`'bn'` or `'en'`)."""
    req_lang = (language or "").strip().lower()
    if req_lang in ("bn", "bengali", "bangla") or req_lang.startswith("bn-"):
        resolved_lang = "bn"
    elif req_lang in ("en", "english") or req_lang.startswith("en-"):
        resolved_lang = "en"
    elif req_lang and req_lang != "auto":
        raise HTTPException(status_code=400, detail="Unsupported TTS language. Use 'auto', 'bn', or 'en'.")
    else:
        detected = detect_language(text)
        resolved_lang = "bn" if detected in ("bn", "banglish") else "en"

    req_voice = (voice or "").strip()
    if req_voice in ALLOWED_TTS_VOICES:
        voice_lang = "bn" if req_voice.startswith("bn-") else "en"
        return req_voice, voice_lang

    if req_voice.lower() == "male":
        selected = "bn-BD-PradeepNeural" if resolved_lang == "bn" else "en-US-GuyNeural"
        return selected, resolved_lang

    if req_voice and req_voice.lower() not in ("female", "default"):
        raise HTTPException(status_code=400, detail=f"Unsupported voice '{req_voice}'.")

    if resolved_lang == "bn":
        default_bn = _resolve_setting("TTS_DEFAULT_VOICE_BN") or "bn-BD-NabanitaNeural"
        return (default_bn if default_bn in ALLOWED_TTS_VOICES else "bn-BD-NabanitaNeural"), "bn"

    default_en = _resolve_setting("TTS_DEFAULT_VOICE_EN") or "en-US-AriaNeural"
    return (default_en if default_en in ALLOWED_TTS_VOICES else "en-US-AriaNeural"), "en"


def normalize_tts_rate(rate: Optional[str]) -> str:
    if not rate or not rate.strip():
        return "+0%"
    val = rate.strip()
    if not _TTS_RATE_RE.match(val):
        raise HTTPException(status_code=400, detail="Invalid speech rate. Use '-50%' to '+50%' (e.g. '+10%').")
    return val


async def synthesize_speech(
    text: str,
    *,
    language: Optional[str] = None,
    voice: Optional[str] = None,
    rate: Optional[str] = None,
) -> Dict[str, Any]:
    """Synthesize spoken MP3 audio using Microsoft Edge Neural TTS (`edge-tts`)."""
    clean_text = prepare_text_for_tts(text)
    if not clean_text:
        raise HTTPException(status_code=400, detail="No readable text provided for speech synthesis.")

    selected_voice, resolved_lang = resolve_tts_voice(clean_text, language=language, voice=voice)
    norm_rate = normalize_tts_rate(rate)

    if edge_tts is None:
        raise HTTPException(
            status_code=503,
            detail="Server TTS engine (edge-tts) is not installed.",
        )

    try:
        communicate = edge_tts.Communicate(clean_text, selected_voice, rate=norm_rate)
        audio_chunks = bytearray()
        async for chunk in communicate.stream():
            if chunk.get("type") == "audio" and chunk.get("data"):
                audio_chunks.extend(chunk["data"])
    except HTTPException:
        raise
    except Exception as exc:
        logger.warning(f"[Voice TTS] edge-tts synthesis failed ({selected_voice}): {exc}")
        raise HTTPException(
            status_code=503,
            detail="Speech synthesis failed. Please try again or use browser audio.",
        )

    if not audio_chunks:
        raise HTTPException(status_code=503, detail="Speech synthesis returned empty audio.")

    return {
        "audio_bytes": bytes(audio_chunks),
        "voice": selected_voice,
        "language": resolved_lang,
    }
