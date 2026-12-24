"""Voice Mode service: Speech-to-Text (Gemini Multimodal + Groq Whisper) and TTS (Microsoft Edge Neural)."""

import asyncio
import io
import logging
import os
import re
import struct
import wave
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
EDGE_TTS_TIMEOUT_S = 6.0
GEMINI_STT_TIMEOUT_S = 25.0
GEMINI_TTS_TIMEOUT_S = 30.0
GEMINI_TTS_MAX_CHARS = 1800
GEMINI_TTS_MODELS = (
    "gemini-3.8-flash-lite-tts",
    "gemini-3.8-flash-tts",
    "gemini-3.1-flash-tts-preview",
)

LEGAL_STT_PROMPT_BN = (
    "বাংলাদেশের আইন, ধারা, অনুচ্ছেদ, চুক্তি, মামলা, নোটিশ, জামিন, "
    "চাকরি, বেতন, বরখাস্ত, জমি, দলিল, চেক বাউন্স, "
    "শ্রম আইন ২০০৬, দণ্ডবিধি ১৮৬০, ফৌজদারি কার্যবিধি, দেওয়ানি কার্যবিধি।"
)
LEGAL_STT_PROMPT_AUTO = (
    "বাংলাদেশের আইন, ধারা, চুক্তি, মামলা, নোটিশ, জামিন, "
    "Contract Act 1872, Bangladesh Labour Act 2006, Penal Code 1860, Section 138।"
)
LEGAL_STT_PROMPT_EN = (
    "Bangladesh law, Contract Act 1872, Bangladesh Labour Act 2006, "
    "Penal Code 1860, CrPC, CPC, Specific Relief Act, "
    "Negotiable Instruments Act Section 138."
)
LEGAL_STT_PROMPT = LEGAL_STT_PROMPT_AUTO

_BENGALI_CHAR_RE = re.compile(r"[\u0980-\u09FF]")
_DISALLOWED_GROQ_SCRIPT_RE = re.compile(
    r"[\u0400-\u04FF\u0600-\u06FF\u0900-\u097F\u0A00-\u0DFF\u0E00-\u0E7F\u4E00-\u9FFF]"
)
_SUSPICIOUS_GROQ_LANGS = {
    "hi", "hindi", "ur", "urdu", "ar", "arabic", "ne", "nepali",
    "mr", "marathi", "pa", "punjabi", "as", "assamese", "sd", "sindhi",
    "ps", "pashto", "fa", "persian", "id", "indonesian", "ms", "malay",
}
_SILENCE_MARKERS = {
    "", "empty string", "(empty string)", "[empty]", "(silence)",
    "[silence]", "silence", "(no speech)", "[no speech]", "no speech",
    "(blank audio)", "[blank_audio]", "[blank audio]", "blank audio",
    "(music)", "[music]", "(noise)", "[noise]", "(static)", "[static]",
    "none", "null", "n/a", "na",
}
_WHISPER_HALLUCINATIONS = {
    "thank you", "thank you very much", "thanks", "thanks for watching",
    "thank you for watching", "thanks for listening", "thank you for listening",
    "you", "bye", "bye bye", "goodbye", "see you", "see you next time",
    "subscribe", "please subscribe", "like and subscribe",
    "subtitles by", "amara.org", "mbc", "okay", "ok", "oh", "um", "uh", "hmm",
    "ধন্যবাদ", "আপনাকে ধন্যবাদ", "সবাইকে ধন্যবাদ", "ধন্যবাদ সবাইকে",
    "দেখার জন্য ধন্যবাদ", "শোনার জন্য ধন্যবাদ", "সাবস্ক্রাইব",
}
_HALLUCINATION_SUBSTRINGS = (
    "subtitles by",
    "transcribed by",
    "translated by",
    "captions by",
    "amara.org",
    "thanks for watching",
    "thank you for watching",
    "thanks for listening",
    "thank you for listening",
    "please subscribe",
    "like and subscribe",
    "সাবটাইটেল",
    "দেখার জন্য ধন্যবাদ",
    "শোনার জন্য ধন্যবাদ",
)
_PROMPT_ECHO_TEXTS = (
    LEGAL_STT_PROMPT_BN,
    LEGAL_STT_PROMPT_AUTO,
    LEGAL_STT_PROMPT_EN,
)
_WORD_RE = re.compile(r"[\w\u0980-\u09FF]+")
_PUNCT_STRIP_CHARS = " .।!?,;:'\"-—–…()[]{}"
_SILENT_WAV_RMS_THRESHOLD = 0.008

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
    "video/mp4": ".m4a",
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
    elif clean_mime and clean_mime in MIME_TO_EXT:
        expected_mime = "audio/webm" if clean_mime == "video/webm" else ("audio/mp4" if clean_mime == "video/mp4" else clean_mime)
        if EXT_TO_MIME.get(ext) != expected_mime:
            ext = MIME_TO_EXT[clean_mime]

    resolved_mime = EXT_TO_MIME.get(ext, "audio/webm")
    if clean_mime and clean_mime in MIME_TO_EXT:
        resolved_mime = "audio/webm" if clean_mime == "video/webm" else ("audio/mp4" if clean_mime == "video/mp4" else clean_mime)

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
    if val in ("bn", "bengali", "bangla", "banglish") or val.startswith("bn-"):
        return "bn"
    if val in ("en", "english") or val.startswith("en-"):
        return "en"
    raise HTTPException(
        status_code=400,
        detail="Unsupported language hint. Use 'auto', 'bn', or 'en'.",
    )


def _normalize_for_echo_check(text: str) -> str:
    return " ".join(_WORD_RE.findall((text or "").lower()))


_NORMALIZED_PROMPTS = tuple(
    p for p in (_normalize_for_echo_check(item) for item in _PROMPT_ECHO_TEXTS) if p
)
_PROMPT_TOKEN_LISTS = tuple(p.split() for p in _NORMALIZED_PROMPTS)


def _is_prompt_echo(text: str) -> bool:
    """Detect when Whisper/Gemini echoes our STT prompt or legacy example text on silence."""
    norm = _normalize_for_echo_check(text)
    if not norm:
        return False
    tokens = norm.split()
    if len(tokens) < 4:
        return False
    for prompt_norm in _NORMALIZED_PROMPTS:
        if len(norm) >= 22 and norm in prompt_norm:
            return True
    # Check for 5+ consecutive tokens copied straight from any STT prompt
    ngram_size = 5
    if len(tokens) >= ngram_size:
        token_ngrams = {
            tuple(tokens[i : i + ngram_size])
            for i in range(len(tokens) - ngram_size + 1)
        }
        for p_tokens in _PROMPT_TOKEN_LISTS:
            if len(p_tokens) < ngram_size:
                continue
            for j in range(len(p_tokens) - ngram_size + 1):
                if tuple(p_tokens[j : j + ngram_size]) in token_ngrams:
                    return True
    return False


def _clean_transcript_text(text: Optional[str]) -> str:
    cleaned = (text or "").strip()
    if len(cleaned) >= 2 and (
        (cleaned[0] == '"' and cleaned[-1] == '"')
        or (cleaned[0] == "'" and cleaned[-1] == "'")
    ):
        cleaned = cleaned[1:-1].strip()
    if not cleaned:
        return ""
    if not _WORD_RE.search(cleaned):
        return ""
    lowered = cleaned.lower()
    stripped = lowered.strip(_PUNCT_STRIP_CHARS)
    if (
        lowered in _SILENCE_MARKERS
        or stripped in _SILENCE_MARKERS
        or lowered in _WHISPER_HALLUCINATIONS
        or stripped in _WHISPER_HALLUCINATIONS
    ):
        return ""
    if any(sub in lowered for sub in _HALLUCINATION_SUBSTRINGS):
        return ""
    if _is_prompt_echo(cleaned):
        return ""
    return cleaned


def _seg_field(seg: Any, key: str) -> Any:
    if isinstance(seg, dict):
        return seg.get(key)
    return getattr(seg, key, None)


def _extract_whisper_text(resp: Any) -> tuple[str, bool]:
    """Extract transcript from Groq Whisper verbose_json, filtering no-speech/hallucinated segments."""
    segments = getattr(resp, "segments", None)
    if isinstance(segments, list) and segments:
        kept_parts: list[str] = []
        for seg in segments:
            no_speech_prob = _seg_field(seg, "no_speech_prob")
            avg_logprob = _seg_field(seg, "avg_logprob")
            compression_ratio = _seg_field(seg, "compression_ratio")

            if no_speech_prob is not None and float(no_speech_prob) >= 0.75:
                continue
            if (
                no_speech_prob is not None
                and avg_logprob is not None
                and float(no_speech_prob) >= 0.55
                and float(avg_logprob) < -0.95
            ):
                continue
            if avg_logprob is not None and float(avg_logprob) < -1.5:
                continue
            if compression_ratio is not None and float(compression_ratio) > 2.4:
                continue

            seg_text = _clean_transcript_text(_seg_field(seg, "text"))
            if seg_text:
                kept_parts.append(seg_text)

        joined = _clean_transcript_text(" ".join(kept_parts))
        return joined, not bool(joined)

    text = _clean_transcript_text(getattr(resp, "text", None))
    return text, not bool(text)


def _is_silent_wav(audio_bytes: bytes) -> bool:
    """Return True if uncompressed 16-bit PCM WAV audio has near-zero energy (silence)."""
    if len(audio_bytes) < 44 or audio_bytes[:4] != b"RIFF":
        return False
    try:
        with wave.open(io.BytesIO(audio_bytes), "rb") as wf:
            if wf.getsampwidth() != 2:
                return False
            n_frames = wf.getnframes()
            if n_frames <= 0:
                return True
            raw = wf.readframes(min(n_frames, 16000 * 30))
        count = len(raw) // 2
        if count <= 0:
            return True
        samples = struct.unpack(f"<{count}h", raw[: count * 2])
        sum_sq = sum(s * s for s in samples)
        rms = (sum_sq / count) ** 0.5 / 32768.0
        return rms < _SILENT_WAV_RMS_THRESHOLD
    except Exception:
        return False


def _select_groq_prompt(language: Optional[str]) -> str:
    if language == "bn":
        return LEGAL_STT_PROMPT_BN
    if language == "en":
        return LEGAL_STT_PROMPT_EN
    return LEGAL_STT_PROMPT_AUTO


def _is_suspicious_groq_result(
    text: str,
    raw_lang: str,
    norm_lang: Optional[str],
) -> Optional[str]:
    # Empty/silence results are valid and must NOT trigger Gemini or forced-'bn' retries
    # (retrying silent audio encourages Whisper/LLMs to hallucinate text).
    if not text:
        return None
    if _DISALLOWED_GROQ_SCRIPT_RE.search(text):
        return "disallowed non-Bengali script detected"
    if norm_lang != "en" and raw_lang in _SUSPICIOUS_GROQ_LANGS:
        return f"suspicious Whisper language '{raw_lang}'"
    if norm_lang == "bn" and not _BENGALI_CHAR_RE.search(text):
        latin_words = re.findall(r"[A-Za-z]+", text)
        if len(latin_words) >= 2:
            return "missing Bengali script for 'bn' hint"
    return None


def _build_gemini_stt_prompt(language: Optional[str]) -> str:
    if language == "bn":
        lang_instruction = (
            "The speaker is in Bangladesh speaking Bengali or Banglish "
            "(Bengali mixed with English words and Bangladesh legal terminology). "
            "Write all Bengali words in standard Bengali script (বাংলা), and keep "
            "spoken English words, statute titles, acronyms, and numbers accurately in "
            "English."
        )
    elif language == "en":
        lang_instruction = (
            "The speaker is primarily using English (possibly with Bangladesh legal "
            "terms, section numbers, or names). Transcribe spoken English accurately."
        )
    else:
        lang_instruction = (
            "The speaker is likely in Bangladesh and may speak Bengali (বাংলা), "
            "Banglish (mixed Bengali and English code-switching in the same sentence), "
            "or English. Detect the language naturally: write spoken Bengali words in "
            "clean standard Bengali script (বাংলা) and keep spoken English words, "
            "legal Act names, acronyms, and section numbers in English. "
            "If the entire query is in English, write it in clean English."
        )

    return (
        "Transcribe the following spoken legal query accurately and verbatim without "
        "translating or answering the question. "
        f"{lang_instruction} "
        "Never transliterate Bengali speech into Hindi, Devanagari, Urdu, or Arabic script. "
        "Return ONLY the plain transcript text with no commentary, quotes, or markdown. "
        "If there is no clear human speech (only silence, breathing, clicks, or background noise), "
        "return an empty string. Never invent, guess, or copy words from these instructions."
    )


def _resolve_stt_provider_order(norm_lang: Optional[str]) -> tuple[str, ...]:
    pref = (_resolve_setting("STT_PROVIDER") or "auto").lower()
    if pref == "gemini":
        return ("gemini", "groq")
    if pref == "groq":
        return ("groq", "gemini")
    # Default "auto": Gemini multimodal handles Bangla & Banglish code-switching far more
    # accurately than distilled Whisper; use Groq fast-path only when explicitly 'en'.
    if norm_lang == "en":
        return ("groq", "gemini")
    return ("gemini", "groq")


def _is_location_blocked_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return "failed_precondition" in msg or "location is not supported" in msg


async def _transcribe_with_groq(
    audio_bytes: bytes,
    safe_filename: str,
    language: Optional[str],
    model_override: Optional[str] = None,
) -> Dict[str, Any]:
    groq_key = _resolve_setting("GROQ_API_KEY")
    if not groq_key or AsyncGroq is None:
        raise RuntimeError("Groq STT client unavailable.")

    stt_model = model_override or _resolve_setting("GROQ_STT_MODEL") or "whisper-large-v3"
    kwargs: Dict[str, Any] = {
        "model": stt_model,
        "file": (safe_filename, audio_bytes),
        "response_format": "verbose_json",
        "prompt": _select_groq_prompt(language),
        "temperature": 0.0,
    }
    if language:
        kwargs["language"] = language

    async with AsyncGroq(api_key=groq_key, timeout=30.0, max_retries=1) as client:
        try:
            resp = await client.audio.transcriptions.create(**kwargs)
        except Exception as exc:
            # Safety fallback to turbo if whisper-large-v3 is temporarily unavailable
            if stt_model == "whisper-large-v3" and "model" in str(exc).lower():
                logger.warning(f"[Voice STT] Groq {stt_model} unavailable, retrying turbo: {exc}")
                stt_model = "whisper-large-v3-turbo"
                kwargs["model"] = stt_model
                resp = await client.audio.transcriptions.create(**kwargs)
            else:
                raise

    text, no_speech = _extract_whisper_text(resp)
    raw_lang = (getattr(resp, "language", None) or "").strip().lower()
    return {
        "text": text,
        "no_speech": no_speech,
        "provider": "groq",
        "model": stt_model,
        "raw_language": raw_lang,
    }


def _build_gemini_client() -> Any:
    gemini_key = _resolve_setting("GEMINI_API_KEY", fallback_env="GOOGLE_API_KEY")
    if not gemini_key or genai is None or genai_types is None:
        raise RuntimeError("Gemini client unavailable.")

    base_url = _resolve_setting("GEMINI_BASE_URL").rstrip("/")
    proxy_secret = _resolve_setting("GEMINI_PROXY_SECRET")
    client_kwargs: Dict[str, Any] = {"api_key": gemini_key}
    if base_url:
        http_opts: Dict[str, Any] = {"base_url": base_url}
        if proxy_secret:
            http_opts["headers"] = {"x-proxy-secret": proxy_secret}
        client_kwargs["http_options"] = genai_types.HttpOptions(**http_opts)
    return genai.Client(**client_kwargs)


async def _transcribe_with_gemini(
    audio_bytes: bytes,
    mime_type: str,
    language: Optional[str],
) -> Dict[str, Any]:
    client = _build_gemini_client()

    models_to_try = []
    for candidate in (
        _resolve_setting("GEMINI_PRIMARY_MODEL") or _resolve_setting("GEMINI_MODEL") or "gemini-3.5-flash-lite",
        _resolve_setting("GEMINI_SECONDARY_MODEL") or "gemini-3-flash-preview",
        _resolve_setting("GEMINI_TERTIARY_MODEL") or "gemini-3.1-flash-lite",
    ):
        if candidate and candidate not in models_to_try:
            models_to_try.append(candidate)

    prompt = _build_gemini_stt_prompt(language)
    audio_part = genai_types.Part.from_bytes(data=audio_bytes, mime_type=mime_type)
    config = (
        genai_types.GenerateContentConfig(temperature=0.0)
        if hasattr(genai_types, "GenerateContentConfig")
        else None
    )
    last_exc: Optional[Exception] = None

    for model_name in models_to_try:
        try:
            gen_kwargs: Dict[str, Any] = {
                "model": model_name,
                "contents": [prompt, audio_part],
            }
            if config is not None:
                gen_kwargs["config"] = config
            response = await asyncio.wait_for(
                client.aio.models.generate_content(**gen_kwargs),
                timeout=GEMINI_STT_TIMEOUT_S,
            )
            text = _clean_transcript_text(getattr(response, "text", None))
            return {
                "text": text,
                "provider": "gemini",
                "model": model_name,
                "raw_language": language or "",
            }
        except Exception as exc:
            last_exc = exc
            logger.warning(f"[Voice STT] Gemini model {model_name} failed: {exc}")
            if _is_location_blocked_error(exc):
                # Geo-fenced region applies to the whole Gemini Developer API; skip remaining tiers.
                break

    raise RuntimeError(f"All Gemini STT models failed: {last_exc}")


async def transcribe_audio(
    audio_bytes: bytes,
    *,
    filename: Optional[str] = None,
    content_type: Optional[str] = None,
    language: Optional[str] = None,
) -> Dict[str, str]:
    """
    Transcribe voice audio using Gemini multimodal STT (primary for Bangla/Banglish/auto)
    and Groq Whisper (`whisper-large-v3-turbo`, primary for explicit English or fallback).
    """
    if len(audio_bytes) < MIN_AUDIO_BYTES:
        raise HTTPException(status_code=400, detail="Audio recording is empty or too short.")

    safe_filename, clean_mime = normalize_audio_upload(filename, content_type)
    norm_lang = normalize_stt_language(language)

    if clean_mime == "audio/wav" and _is_silent_wav(audio_bytes):
        logger.info("[Voice STT] Skipping silent WAV audio (near-zero RMS energy).")
        return {
            "text": "",
            "language": norm_lang or "en",
            "provider": "local-vad",
            "model": "rms-silence-gate",
        }

    groq_ready = bool(_resolve_setting("GROQ_API_KEY") and AsyncGroq is not None)
    gemini_ready = bool(
        _resolve_setting("GEMINI_API_KEY", fallback_env="GOOGLE_API_KEY")
        and genai is not None
        and genai_types is not None
    )
    provider_order = _resolve_stt_provider_order(norm_lang)

    result: Optional[Dict[str, Any]] = None
    fallback_groq_result: Optional[Dict[str, Any]] = None
    tried_providers: set[str] = set()

    for provider in provider_order:
        if provider == "gemini" and gemini_ready:
            tried_providers.add("gemini")
            try:
                result = await _transcribe_with_gemini(audio_bytes, clean_mime, norm_lang)
                break
            except Exception as exc:
                logger.warning(f"[Voice STT] Gemini STT failed, attempting fallback: {exc}")
        elif provider == "groq" and groq_ready:
            tried_providers.add("groq")
            try:
                candidate = await _transcribe_with_groq(audio_bytes, safe_filename, norm_lang)
                suspicious_reason = _is_suspicious_groq_result(
                    candidate["text"],
                    candidate["raw_language"],
                    norm_lang,
                )
                can_retry_gemini = gemini_ready and "gemini" not in tried_providers
                if suspicious_reason and can_retry_gemini:
                    logger.warning(
                        f"[Voice STT] Groq result suspicious ({suspicious_reason}); retrying with Gemini."
                    )
                    if candidate["text"] and not _DISALLOWED_GROQ_SCRIPT_RE.search(candidate["text"]):
                        fallback_groq_result = candidate
                    continue
                # If Gemini isn't usable (missing/geo-blocked/already failed) and Auto mode
                # misidentified Bangla as Hindi/Urdu/foreign script, force a 'bn' Whisper pass.
                if suspicious_reason and norm_lang != "bn":
                    logger.warning(
                        f"[Voice STT] Groq auto-detect suspicious ({suspicious_reason}); forcing language='bn' retry."
                    )
                    bn_candidate = await _transcribe_with_groq(audio_bytes, safe_filename, "bn")
                    bn_suspicious = _is_suspicious_groq_result(
                        bn_candidate["text"],
                        bn_candidate["raw_language"],
                        "bn",
                    )
                    if bn_candidate["text"] and not _DISALLOWED_GROQ_SCRIPT_RE.search(bn_candidate["text"]):
                        if not bn_suspicious or _BENGALI_CHAR_RE.search(bn_candidate["text"]):
                            result = bn_candidate
                            break
                result = candidate
                break
            except Exception as exc:
                logger.warning(f"[Voice STT] Groq Whisper failed, attempting fallback: {exc}")

    if result is None and fallback_groq_result is not None:
        result = fallback_groq_result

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
    sec_word = "ধারা" if _BENGALI_CHAR_RE.search(cleaned) else "Section"
    cleaned = re.sub(r"§\s*", f"{sec_word} ", cleaned)
    cleaned = re.sub(r"(\*\*|__|\*|_|~~)", "", cleaned)
    cleaned = re.sub(r"([^\s.।!?:;,])\n+", r"\1. ", cleaned)
    cleaned = re.sub(r"\n{2,}", ". ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()

    if len(cleaned) > max_chars:
        truncated = cleaned[:max_chars]
        last_space = truncated.rfind(" ")
        if last_space > max_chars // 2:
            truncated = truncated[:last_space]
        stripped = truncated.rstrip(" ,;:-")
        cleaned = stripped if stripped.endswith((".", "।", "!", "?")) else f"{stripped}."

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


def _ensure_wav_bytes(audio_bytes: bytes, mime_type: str) -> bytes:
    """Ensure Gemini TTS output bytes are wrapped in a valid RIFF/WAVE container."""
    low_mime = (mime_type or "").lower()
    if audio_bytes[:4] == b"RIFF" or "wav" in low_mime:
        return audio_bytes

    rate_match = re.search(r"rate=(\d+)", low_mime)
    ch_match = re.search(r"channels=(\d+)", low_mime)
    sample_rate = int(rate_match.group(1)) if rate_match else 24000
    channels = int(ch_match.group(1)) if ch_match else 1

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(audio_bytes)
    return buf.getvalue()


def _resolve_gemini_tts_voice(selected_voice: str, raw_voice: Optional[str]) -> str:
    req = (raw_voice or "").strip().lower()
    if req == "male" or "Pradeep" in selected_voice or "Guy" in selected_voice or "Ryan" in selected_voice:
        return "Charon"
    return "Kore"


async def _synthesize_with_gemini_tts(
    clean_text: str,
    selected_voice: str,
    raw_voice: Optional[str] = None,
) -> tuple[bytes, str]:
    """Synthesize spoken WAV audio via Gemini TTS (supports mixed Bengali and English)."""
    client = _build_gemini_client()
    voice_name = _resolve_gemini_tts_voice(selected_voice, raw_voice)
    override_model = _resolve_setting("GEMINI_TTS_MODEL")
    models_to_try = [override_model] if override_model else []
    for m in GEMINI_TTS_MODELS:
        if m not in models_to_try:
            models_to_try.append(m)

    prompt = (
        "Read the following legal guidance aloud clearly and naturally, word for word, "
        "in its original Bengali and English without translating or skipping any words:\n\n"
        f"{clean_text}"
    )
    base_config = genai_types.GenerateContentConfig(response_modalities=["AUDIO"])
    voice_config = genai_types.GenerateContentConfig(
        response_modalities=["AUDIO"],
        speech_config=genai_types.SpeechConfig(
            voice_config=genai_types.VoiceConfig(
                prebuilt_voice_config=genai_types.PrebuiltVoiceConfig(voice_name=voice_name)
            )
        ),
    )

    last_exc: Optional[Exception] = None
    for model_name in models_to_try:
        # gemini-3.8-flash*-tts rejects speechConfig on some proxy/API routes and does not need it
        cfg = base_config if "3.8" in model_name else voice_config
        try:
            try:
                resp = await asyncio.wait_for(
                    client.aio.models.generate_content(
                        model=model_name,
                        contents=prompt,
                        config=cfg,
                    ),
                    timeout=GEMINI_TTS_TIMEOUT_S,
                )
            except Exception as first_exc:
                if cfg is not base_config and "speechconfig" in str(first_exc).lower():
                    logger.info(f"[Voice TTS] Retrying {model_name} without speechConfig...")
                    resp = await asyncio.wait_for(
                        client.aio.models.generate_content(
                            model=model_name,
                            contents=prompt,
                            config=base_config,
                        ),
                        timeout=GEMINI_TTS_TIMEOUT_S,
                    )
                else:
                    raise

            for cand in getattr(resp, "candidates", None) or []:
                content = getattr(cand, "content", None)
                for part in getattr(content, "parts", None) or []:
                    inline = getattr(part, "inline_data", None)
                    data = getattr(inline, "data", None) if inline is not None else None
                    if data:
                        mime = getattr(inline, "mime_type", "") or ""
                        return _ensure_wav_bytes(data, mime), f"gemini:{model_name}:{voice_name}"
            raise RuntimeError(f"Gemini TTS model {model_name} returned no audio bytes.")
        except Exception as exc:
            last_exc = exc
            logger.warning(f"[Voice TTS] Gemini TTS model {model_name} failed: {exc}")
            if _is_location_blocked_error(exc):
                break

    raise RuntimeError(f"All Gemini TTS models failed: {last_exc}")


async def _synthesize_with_edge_tts(clean_text: str, selected_voice: str, norm_rate: str) -> bytes:
    if edge_tts is None:
        raise RuntimeError("edge-tts package is not installed.")

    async def _stream() -> bytes:
        communicate = edge_tts.Communicate(clean_text, selected_voice, rate=norm_rate)
        audio_chunks = bytearray()
        async for chunk in communicate.stream():
            if chunk.get("type") == "audio" and chunk.get("data"):
                audio_chunks.extend(chunk["data"])
        return bytes(audio_chunks)

    data = await asyncio.wait_for(_stream(), timeout=EDGE_TTS_TIMEOUT_S)
    if not data:
        raise RuntimeError("edge-tts returned empty audio.")
    return data


async def synthesize_speech(
    text: str,
    *,
    language: Optional[str] = None,
    voice: Optional[str] = None,
    rate: Optional[str] = None,
) -> Dict[str, Any]:
    """Synthesize spoken audio using Edge Neural TTS with automatic Gemini TTS fallback."""
    clean_text = prepare_text_for_tts(text)
    if not clean_text:
        raise HTTPException(status_code=400, detail="No readable text provided for speech synthesis.")

    selected_voice, resolved_lang = resolve_tts_voice(clean_text, language=language, voice=voice)
    norm_rate = normalize_tts_rate(rate)
    tts_pref = (_resolve_setting("TTS_PROVIDER") or "auto").lower()

    if tts_pref != "gemini" and edge_tts is not None:
        try:
            audio_bytes = await _synthesize_with_edge_tts(clean_text, selected_voice, norm_rate)
            return {
                "audio_bytes": audio_bytes,
                "voice": selected_voice,
                "language": resolved_lang,
                "media_type": "audio/mpeg",
                "provider": "edge-tts",
            }
        except HTTPException:
            raise
        except Exception as exc:
            logger.warning(f"[Voice TTS] edge-tts failed ({selected_voice}), trying Gemini TTS fallback: {exc}")

    gemini_key = _resolve_setting("GEMINI_API_KEY", fallback_env="GOOGLE_API_KEY")
    if gemini_key and genai is not None and genai_types is not None:
        try:
            gemini_text = prepare_text_for_tts(text, max_chars=GEMINI_TTS_MAX_CHARS)
            audio_bytes, gemini_voice = await _synthesize_with_gemini_tts(
                gemini_text, selected_voice, raw_voice=voice
            )
            return {
                "audio_bytes": audio_bytes,
                "voice": gemini_voice,
                "language": resolved_lang,
                "media_type": "audio/wav",
                "provider": "gemini-tts",
            }
        except Exception as exc:
            logger.warning(f"[Voice TTS] Gemini TTS failed: {exc}")

    raise HTTPException(
        status_code=503,
        detail="Speech synthesis failed. Please try again or use browser audio.",
    )
