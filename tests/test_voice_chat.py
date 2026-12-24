"""
Voice Mode (STT + TTS) tests for Legal Chat.

Tests audio upload validation, language normalization, Markdown->TTS text
cleaning, Groq->Gemini STT fallback, Edge TTS synthesis, and chat voice endpoints
using mocks (no live API calls or database required).
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException
from starlette.datastructures import UploadFile
import io

from app.api.chat import VoiceTtsRequest, synthesize_chat_speech, transcribe_chat_voice
from app.core.security import detect_language
from app.models.user import SubscriptionTier, User, UserRole
from app.services import query_analyzer as qa_svc
from app.services import voice as voice_svc


def _make_user(user_id: int = 101) -> User:
    return User(
        id=user_id,
        email="voice-test@example.com",
        hashed_password="x",
        full_name="Voice Tester",
        role=UserRole.GENERAL,
        subscription_tier=SubscriptionTier.FREE,
        is_active=True,
        is_verified=True,
    )


def test_normalize_audio_upload_accepts_browser_codecs():
    name, mime = voice_svc.normalize_audio_upload("clip.webm", "audio/webm;codecs=opus")
    assert name == "clip.webm"
    assert mime == "audio/webm"

    name2, mime2 = voice_svc.normalize_audio_upload("safari.m4a", "audio/mp4")
    assert name2 == "safari.m4a"
    assert mime2 == "audio/mp4"

    name3, mime3 = voice_svc.normalize_audio_upload("note.opus", "audio/ogg;codecs=opus")
    assert name3 == "note.ogg"
    assert mime3 == "audio/ogg"

    name4, mime4 = voice_svc.normalize_audio_upload("voice.webm", "audio/mp4")
    assert name4 == "voice.m4a"
    assert mime4 == "audio/mp4"

    name5, mime5 = voice_svc.normalize_audio_upload("safari.mp4", "video/mp4")
    assert name5 == "safari.mp4"
    assert mime5 == "audio/mp4"

    name6, mime6 = voice_svc.normalize_audio_upload("voice.webm", "video/mp4")
    assert name6 == "voice.m4a"
    assert mime6 == "audio/mp4"


def test_normalize_audio_upload_rejects_unsupported_formats():
    with pytest.raises(HTTPException) as exc:
        voice_svc.normalize_audio_upload("payload.exe", "application/octet-stream")
    assert exc.value.status_code == 400

    with pytest.raises(HTTPException) as exc2:
        voice_svc.normalize_audio_upload("notes.txt", "text/plain")
    assert exc2.value.status_code == 400


def test_normalize_stt_language_variants():
    assert voice_svc.normalize_stt_language(None) is None
    assert voice_svc.normalize_stt_language("auto") is None
    assert voice_svc.normalize_stt_language("bn-BD") == "bn"
    assert voice_svc.normalize_stt_language("banglish") == "bn"
    assert voice_svc.normalize_stt_language("en-US") == "en"

    with pytest.raises(HTTPException) as exc:
        voice_svc.normalize_stt_language("fr")
    assert exc.value.status_code == 400


def test_detect_language_handles_bangla_banglish_and_english_accurately():
    assert detect_language("আমার employer notice ছাড়া চাকরি থেকে বাদ দিয়েছে।") == "bn"
    assert detect_language("amr sathe protarona hoise.") == "banglish"
    assert detect_language("cheque bounce korle 138 dharay ki shasti hoy?") == "banglish"
    assert detect_language("police arrest korle koto ghontar moddhe court e tola badhyotamulok?") == "banglish"
    assert detect_language("voice mode e to bangla ba banglish tik moto bojte pare na") == "banglish"
    assert detect_language("she was fired from her job without notice") == "en"
    assert detect_language("What does Section 27 of Contract Act say?") == "en"


def test_query_analyzer_extracts_banglish_sections_and_acts():
    assert qa_svc._extract_explicit_sections("cheque bounce korle 138 dharay ki shasti hoy?") == ["138"]
    assert qa_svc._extract_explicit_sections("dhara 27 ar 28 onujayi") == ["27", "28"]
    fb = qa_svc._fallback("amar protarona o cheque bounce niye case", [])
    assert "Penal Code" in fb.detected_acts
    assert "Negotiable Instruments Act" in fb.detected_acts
    assert "138" in fb.inferred_sections


def test_prepare_text_for_tts_strips_markdown_and_keeps_bengali():
    raw = (
        "### আইনি বিশ্লেষণ\n\n"
        "**বাংলাদেশ শ্রম আইন, ২০০৬** অনুযায়ী [ধারা ২৬](https://bdlaws.minlaw.gov.bd/act-952.html) প্রযোজ্য।\n"
        "- নোটিশ সময়কাল: `120 days`\n"
        "https://example.com/ignore-raw-url"
    )
    cleaned = voice_svc.prepare_text_for_tts(raw)
    assert "###" not in cleaned
    assert "**" not in cleaned
    assert "https://" not in cleaned
    assert "বাংলাদেশ শ্রম আইন, ২০০৬" in cleaned
    assert "ধারা ২৬" in cleaned
    assert "120 days" in cleaned

    sec_cleaned = voice_svc.prepare_text_for_tts("§ 27 অনুযায়ী চুক্তি বাতিল।")
    assert "ধারা 27" in sec_cleaned
    long_bn = ("বাংলাদেশ শ্রম আইন অনুযায়ী ধারা। " * 200).strip()
    truncated_bn = voice_svc.prepare_text_for_tts(long_bn, max_chars=200)
    assert not truncated_bn.endswith("।.")


def test_resolve_tts_voice_and_rate_validation():
    v_bn, l_bn = voice_svc.resolve_tts_voice("চুক্তি আইন ১৮৭২ এর ধারা ২৭")
    assert v_bn == "bn-BD-NabanitaNeural"
    assert l_bn == "bn"

    v_bn_male, _ = voice_svc.resolve_tts_voice("আইনি পরামর্শ", voice="male")
    assert v_bn_male == "bn-BD-PradeepNeural"

    v_en, l_en = voice_svc.resolve_tts_voice("Section 27 of the Contract Act 1872.")
    assert v_en == "en-US-AriaNeural"
    assert l_en == "en"

    assert voice_svc.normalize_tts_rate("+15%") == "+15%"
    with pytest.raises(HTTPException) as exc:
        voice_svc.normalize_tts_rate("+99%")
    assert exc.value.status_code == 400


@pytest.mark.asyncio
async def test_transcribe_audio_uses_groq_whisper(monkeypatch):
    monkeypatch.setattr(voice_svc.settings, "GROQ_API_KEY", "test-groq-key")
    monkeypatch.setattr(voice_svc.settings, "GROQ_STT_MODEL", "whisper-large-v3-turbo")
    monkeypatch.setattr(voice_svc.settings, "GEMINI_API_KEY", "")

    mock_create = AsyncMock(
        return_value=SimpleNamespace(
            text="চাকরি থেকে নোটিশ ছাড়া বরখাস্ত করলে কী প্রতিকার আছে?",
            language="bn",
        )
    )
    mock_client = MagicMock()
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=None)
    mock_client.audio.transcriptions.create = mock_create
    monkeypatch.setattr(voice_svc, "AsyncGroq", MagicMock(return_value=mock_client))

    res = await voice_svc.transcribe_audio(
        b"OggS" + b"\x00" * 256,
        filename="query.webm",
        content_type="audio/webm;codecs=opus",
    )
    assert res["provider"] == "groq"
    assert res["model"] == "whisper-large-v3-turbo"
    assert res["language"] == "bn"
    assert "বরখাস্ত" in res["text"]
    assert mock_create.await_args.kwargs["model"] == "whisper-large-v3-turbo"


@pytest.mark.asyncio
async def test_transcribe_audio_falls_back_to_gemini_when_groq_fails(monkeypatch):
    monkeypatch.setattr(voice_svc.settings, "GROQ_API_KEY", "test-groq-key")
    monkeypatch.setattr(voice_svc.settings, "GEMINI_API_KEY", "test-gemini-key")
    monkeypatch.setattr(voice_svc.settings, "GEMINI_PRIMARY_MODEL", "gemini-3.5-flash-lite")

    mock_create = AsyncMock(side_effect=RuntimeError("429 Rate limit reached"))
    mock_groq_client = MagicMock()
    mock_groq_client.__aenter__ = AsyncMock(return_value=mock_groq_client)
    mock_groq_client.__aexit__ = AsyncMock(return_value=None)
    mock_groq_client.audio.transcriptions.create = mock_create
    monkeypatch.setattr(voice_svc, "AsyncGroq", MagicMock(return_value=mock_groq_client))

    mock_gen = AsyncMock(
        return_value=SimpleNamespace(text="What does Section 27 of Contract Act say?")
    )
    mock_gemini_client = MagicMock()
    mock_gemini_client.aio.models.generate_content = mock_gen
    monkeypatch.setattr(
        voice_svc,
        "genai",
        SimpleNamespace(Client=MagicMock(return_value=mock_gemini_client)),
    )

    res = await voice_svc.transcribe_audio(
        b"RIFF" + b"\x00" * 256,
        filename="query.wav",
        content_type="audio/wav",
    )
    assert res["provider"] == "gemini"
    assert res["model"] == "gemini-3.5-flash-lite"
    assert res["language"] == "en"
    assert "Section 27" in res["text"]


@pytest.mark.asyncio
async def test_transcribe_audio_prefers_gemini_for_auto_and_bangla_mixed_speech(monkeypatch):
    monkeypatch.setattr(voice_svc.settings, "STT_PROVIDER", "auto")
    monkeypatch.setattr(voice_svc.settings, "GROQ_API_KEY", "test-groq-key")
    monkeypatch.setattr(voice_svc.settings, "GEMINI_API_KEY", "test-gemini-key")
    monkeypatch.setattr(voice_svc.settings, "GEMINI_PRIMARY_MODEL", "gemini-3.5-flash-lite")

    mock_groq_create = AsyncMock()
    mock_groq_client = MagicMock()
    mock_groq_client.__aenter__ = AsyncMock(return_value=mock_groq_client)
    mock_groq_client.__aexit__ = AsyncMock(return_value=None)
    mock_groq_client.audio.transcriptions.create = mock_groq_create
    monkeypatch.setattr(voice_svc, "AsyncGroq", MagicMock(return_value=mock_groq_client))

    mock_gen = AsyncMock(
        return_value=SimpleNamespace(
            text="আমার employer notice ছাড়া চাকরি থেকে বাদ দিয়েছে, Labour Act-এর Section 26-এ কী প্রতিকার?"
        )
    )
    mock_gemini_client = MagicMock()
    mock_gemini_client.aio.models.generate_content = mock_gen
    monkeypatch.setattr(
        voice_svc,
        "genai",
        SimpleNamespace(Client=MagicMock(return_value=mock_gemini_client)),
    )

    res = await voice_svc.transcribe_audio(
        b"OggS" + b"\x00" * 256,
        filename="query.webm",
        content_type="audio/webm;codecs=opus",
        language="auto",
    )
    assert res["provider"] == "gemini"
    assert res["language"] == "bn"
    assert "Labour Act" in res["text"]
    mock_groq_create.assert_not_awaited()


@pytest.mark.asyncio
async def test_transcribe_audio_falls_back_to_groq_bn_when_gemini_fails(monkeypatch):
    monkeypatch.setattr(voice_svc.settings, "STT_PROVIDER", "auto")
    monkeypatch.setattr(voice_svc.settings, "GROQ_API_KEY", "test-groq-key")
    monkeypatch.setattr(voice_svc.settings, "GROQ_STT_MODEL", "whisper-large-v3-turbo")
    monkeypatch.setattr(voice_svc.settings, "GEMINI_API_KEY", "test-gemini-key")

    mock_gen = AsyncMock(side_effect=RuntimeError("503 Gemini busy"))
    mock_gemini_client = MagicMock()
    mock_gemini_client.aio.models.generate_content = mock_gen
    monkeypatch.setattr(
        voice_svc,
        "genai",
        SimpleNamespace(Client=MagicMock(return_value=mock_gemini_client)),
    )

    mock_groq_create = AsyncMock(
        return_value=SimpleNamespace(text="চুক্তি আইন ১৮৭২ অনুযায়ী ধারা ২৭।", language="bn")
    )
    mock_groq_client = MagicMock()
    mock_groq_client.__aenter__ = AsyncMock(return_value=mock_groq_client)
    mock_groq_client.__aexit__ = AsyncMock(return_value=None)
    mock_groq_client.audio.transcriptions.create = mock_groq_create
    monkeypatch.setattr(voice_svc, "AsyncGroq", MagicMock(return_value=mock_groq_client))

    res = await voice_svc.transcribe_audio(
        b"OggS" + b"\x00" * 256,
        filename="query.webm",
        content_type="audio/webm",
        language="bn",
    )
    assert res["provider"] == "groq"
    assert res["language"] == "bn"
    assert mock_groq_create.await_args.kwargs["language"] == "bn"
    assert mock_groq_create.await_args.kwargs["prompt"] == voice_svc.LEGAL_STT_PROMPT_BN


@pytest.mark.asyncio
async def test_transcribe_audio_rejects_suspicious_groq_script_and_retries_gemini(monkeypatch):
    monkeypatch.setattr(voice_svc.settings, "STT_PROVIDER", "groq")
    monkeypatch.setattr(voice_svc.settings, "GROQ_API_KEY", "test-groq-key")
    monkeypatch.setattr(voice_svc.settings, "GEMINI_API_KEY", "test-gemini-key")
    monkeypatch.setattr(voice_svc.settings, "GEMINI_PRIMARY_MODEL", "gemini-3.5-flash-lite")

    mock_groq_create = AsyncMock(
        return_value=SimpleNamespace(text="हमारी कंपनी ने बिना नोटिस निकाल दिया", language="hindi")
    )
    mock_groq_client = MagicMock()
    mock_groq_client.__aenter__ = AsyncMock(return_value=mock_groq_client)
    mock_groq_client.__aexit__ = AsyncMock(return_value=None)
    mock_groq_client.audio.transcriptions.create = mock_groq_create
    monkeypatch.setattr(voice_svc, "AsyncGroq", MagicMock(return_value=mock_groq_client))

    mock_gen = AsyncMock(
        return_value=SimpleNamespace(text="আমার কোম্পানি নোটিশ ছাড়া চাকরি থেকে বের করে দিয়েছে")
    )
    mock_gemini_client = MagicMock()
    mock_gemini_client.aio.models.generate_content = mock_gen
    monkeypatch.setattr(
        voice_svc,
        "genai",
        SimpleNamespace(Client=MagicMock(return_value=mock_gemini_client)),
    )

    res = await voice_svc.transcribe_audio(
        b"OggS" + b"\x00" * 256,
        filename="query.webm",
        content_type="audio/webm",
        language="auto",
    )
    assert res["provider"] == "gemini"
    assert res["language"] == "bn"
    assert "কোম্পানি" in res["text"]


@pytest.mark.asyncio
async def test_transcribe_audio_rejects_empty_clip():
    with pytest.raises(HTTPException) as exc:
        await voice_svc.transcribe_audio(b"123", filename="empty.webm")
    assert exc.value.status_code == 400


@pytest.mark.asyncio
async def test_synthesize_speech_with_mock_edge_tts(monkeypatch):
    captured = {}

    class FakeCommunicate:
        def __init__(self, text, voice, rate="+0%"):
            captured["text"] = text
            captured["voice"] = voice
            captured["rate"] = rate

        async def stream(self):
            yield {"type": "audio", "data": b"ID3"}
            yield {"type": "WordBoundary", "data": None}
            yield {"type": "audio", "data": b"\xff\xfb\x90"}

    monkeypatch.setattr(voice_svc, "edge_tts", SimpleNamespace(Communicate=FakeCommunicate))

    res = await voice_svc.synthesize_speech("**বাংলাদেশের সংবিধান** অনুযায়ী মৌলিক অধিকার।")
    assert res["voice"] == "bn-BD-NabanitaNeural"
    assert res["language"] == "bn"
    assert res["audio_bytes"] == b"ID3\xff\xfb\x90"
    assert "**" not in captured["text"]


@pytest.mark.asyncio
async def test_synthesize_speech_returns_503_when_all_tts_unavailable(monkeypatch):
    monkeypatch.setattr(voice_svc, "edge_tts", None)
    monkeypatch.setattr(voice_svc.settings, "GEMINI_API_KEY", "")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    with pytest.raises(HTTPException) as exc:
        await voice_svc.synthesize_speech("Hello legal world")
    assert exc.value.status_code == 503


@pytest.mark.asyncio
async def test_synthesize_speech_falls_back_to_gemini_tts_when_edge_tts_fails(monkeypatch):
    class BrokenCommunicate:
        def __init__(self, text, voice, rate="+0%"):
            pass

        async def stream(self):
            raise RuntimeError("403 Invalid response status")
            yield  # pragma: no cover

    monkeypatch.setattr(voice_svc, "edge_tts", SimpleNamespace(Communicate=BrokenCommunicate))
    monkeypatch.setattr(voice_svc.settings, "GEMINI_API_KEY", "test-gemini-key")

    pcm_bytes = b"\x00\x00\x10\x00" * 100
    fake_part = SimpleNamespace(
        inline_data=SimpleNamespace(data=pcm_bytes, mime_type="audio/l16; rate=24000; channels=1")
    )
    fake_resp = SimpleNamespace(candidates=[SimpleNamespace(content=SimpleNamespace(parts=[fake_part]))])
    mock_gen = AsyncMock(return_value=fake_resp)
    mock_client = MagicMock()
    mock_client.aio.models.generate_content = mock_gen
    monkeypatch.setattr(
        voice_svc,
        "genai",
        SimpleNamespace(Client=MagicMock(return_value=mock_client)),
    )

    res = await voice_svc.synthesize_speech("বাংলাদেশ দণ্ডবিধি ১৮৬০-এর ধারা ৩২৩ অনুযায়ী শাস্তি।")
    assert res["provider"] == "gemini-tts"
    assert res["media_type"] == "audio/wav"
    assert res["language"] == "bn"
    assert res["audio_bytes"][:4] == b"RIFF"
    assert res["audio_bytes"][8:12] == b"WAVE"
    called_cfg = mock_gen.await_args.kwargs["config"]
    assert getattr(called_cfg, "speech_config", None) is None


@pytest.mark.asyncio
async def test_chat_voice_endpoints_enforce_size_and_return_responses(monkeypatch):
    user = _make_user(user_id=777)

    # Oversized upload -> 413
    monkeypatch.setattr(voice_svc.settings, "MAX_VOICE_UPLOAD_MB", 1)
    big_file = UploadFile(
        file=io.BytesIO(b"a" * (1024 * 1024 + 64)),
        filename="too-big.webm",
        headers={"content-type": "audio/webm"},
    )
    with pytest.raises(HTTPException) as exc:
        await transcribe_chat_voice(audio=big_file, language="auto", current_user=user)
    assert exc.value.status_code == 413

    # Valid TTS endpoint call (edge-tts MP3)
    async def fake_tts(text, language=None, voice=None, rate=None):
        return {"audio_bytes": b"FAKE_MP3", "voice": "en-US-AriaNeural", "language": "en"}

    monkeypatch.setattr("app.api.chat.synthesize_speech", fake_tts)
    tts_resp = await synthesize_chat_speech(
        payload=VoiceTtsRequest(text="Section 27 makes restraint of trade void."),
        current_user=user,
    )
    assert tts_resp.media_type == "audio/mpeg"
    assert tts_resp.body == b"FAKE_MP3"
    assert tts_resp.headers["X-TTS-Voice"] == "en-US-AriaNeural"

    # Gemini TTS fallback WAV media type
    async def fake_gemini_tts(text, language=None, voice=None, rate=None):
        return {
            "audio_bytes": b"RIFF....WAVE",
            "voice": "gemini:gemini-3.8-flash-lite-tts:Kore",
            "language": "bn",
            "media_type": "audio/wav",
            "provider": "gemini-tts",
        }

    monkeypatch.setattr("app.api.chat.synthesize_speech", fake_gemini_tts)
    wav_resp = await synthesize_chat_speech(
        payload=VoiceTtsRequest(text="ধারা ৩২৩ অনুযায়ী শাস্তি।"),
        current_user=user,
    )
    assert wav_resp.media_type == "audio/wav"
    assert wav_resp.headers["X-TTS-Provider"] == "gemini-tts"

    # Long Markdown answer (>6000 raw chars) should be accepted cleanly by VoiceTtsRequest
    long_markdown = ("[ধারা ২৬](https://bdlaws.minlaw.gov.bd/act-952.html) অনুযায়ী নোটিশ। " * 120).strip()
    assert len(long_markdown) > 6000
    long_req = VoiceTtsRequest(text=long_markdown)
    assert len(long_req.text) > 6000
    assert len(voice_svc.prepare_text_for_tts(long_req.text)) <= voice_svc.MAX_TTS_CHARS


@pytest.mark.asyncio
async def test_gemini_location_block_fast_skips_and_groq_retries_bn(monkeypatch):
    monkeypatch.setattr(voice_svc.settings, "STT_PROVIDER", "auto")
    monkeypatch.setattr(voice_svc.settings, "GROQ_API_KEY", "test-groq-key")
    monkeypatch.setattr(voice_svc.settings, "GROQ_STT_MODEL", "whisper-large-v3")
    monkeypatch.setattr(voice_svc.settings, "GEMINI_API_KEY", "test-gemini-key")

    mock_gen = AsyncMock(
        side_effect=RuntimeError("400 FAILED_PRECONDITION: User location is not supported for the API use.")
    )
    mock_gemini_client = MagicMock()
    mock_gemini_client.aio.models.generate_content = mock_gen
    monkeypatch.setattr(
        voice_svc,
        "genai",
        SimpleNamespace(Client=MagicMock(return_value=mock_gemini_client)),
    )

    # First Groq auto call misdetects Hindi; second forced language='bn' call succeeds in Bengali
    mock_groq_create = AsyncMock(
        side_effect=[
            SimpleNamespace(text="हमारी कंपनी ने नोटिस के बिना निकाल दिया", language="hindi"),
            SimpleNamespace(text="আমার কোম্পানি নোটিশ ছাড়া চাকরি থেকে বের করে দিয়েছে", language="bn"),
        ]
    )
    mock_groq_client = MagicMock()
    mock_groq_client.__aenter__ = AsyncMock(return_value=mock_groq_client)
    mock_groq_client.__aexit__ = AsyncMock(return_value=None)
    mock_groq_client.audio.transcriptions.create = mock_groq_create
    monkeypatch.setattr(voice_svc, "AsyncGroq", MagicMock(return_value=mock_groq_client))

    res = await voice_svc.transcribe_audio(
        b"OggS" + b"\x00" * 256,
        filename="query.webm",
        content_type="audio/webm",
        language="auto",
    )
    # Geo-block stops Gemini waterfall on the very first call (not 3 wasted calls)
    assert mock_gen.await_count == 1
    assert mock_groq_create.await_count == 2
    assert mock_groq_create.await_args_list[1].kwargs["language"] == "bn"
    assert mock_groq_create.await_args_list[1].kwargs["model"] == "whisper-large-v3"
    assert res["provider"] == "groq"
    assert res["model"] == "whisper-large-v3"
    assert res["language"] == "bn"
    assert "কোম্পানি" in res["text"]


@pytest.mark.asyncio
async def test_gemini_stt_uses_proxy_base_url_and_secret(monkeypatch):
    monkeypatch.setattr(voice_svc.settings, "STT_PROVIDER", "gemini")
    monkeypatch.setattr(voice_svc.settings, "GEMINI_API_KEY", "test-gemini-key")
    monkeypatch.setattr(voice_svc.settings, "GEMINI_BASE_URL", "https://proxy.example.com/api/gemini-proxy/")
    monkeypatch.setattr(voice_svc.settings, "GEMINI_PROXY_SECRET", "secret-token-123")
    monkeypatch.setattr(voice_svc.settings, "GROQ_API_KEY", "")

    captured = {}
    mock_gen = AsyncMock(return_value=SimpleNamespace(text="বাংলা আইনি প্রশ্ন"))

    def fake_client(**kwargs):
        captured.update(kwargs)
        c = MagicMock()
        c.aio.models.generate_content = mock_gen
        return c

    monkeypatch.setattr(voice_svc, "genai", SimpleNamespace(Client=fake_client))

    res = await voice_svc.transcribe_audio(
        b"OggS" + b"\x00" * 256,
        filename="query.webm",
        content_type="audio/webm",
        language="bn",
    )
    assert res["provider"] == "gemini"
    assert res["text"] == "বাংলা আইনি প্রশ্ন"
    assert captured["http_options"].base_url == "https://proxy.example.com/api/gemini-proxy"
    assert captured["http_options"].headers == {"x-proxy-secret": "secret-token-123"}


def test_clean_transcript_text_filters_hallucinations_and_prompt_echoes():
    # Classic Whisper silence hallucinations (with/without punctuation)
    assert voice_svc._clean_transcript_text("Thank you for watching.") == ""
    assert voice_svc._clean_transcript_text("Subtitles by Amara.org") == ""
    assert voice_svc._clean_transcript_text("ধন্যবাদ।") == ""
    assert voice_svc._clean_transcript_text("দেখার জন্য ধন্যবাদ!") == ""
    assert voice_svc._clean_transcript_text("[BLANK_AUDIO]") == ""
    assert voice_svc._clean_transcript_text("...") == ""

    # Prompt echoing on silence
    assert voice_svc._clean_transcript_text(voice_svc.LEGAL_STT_PROMPT_BN) == ""
    assert voice_svc._clean_transcript_text(
        "বাংলাদেশের আইন, ধারা, অনুচ্ছেদ, চুক্তি, মামলা, নোটিশ"
    ) == ""
    assert voice_svc._clean_transcript_text(
        "Contract Act 1872, Bangladesh Labour Act 2006, Penal Code 1860"
    ) == ""

    # Real legal queries must NOT be dropped
    assert voice_svc._clean_transcript_text("Contract Act 1872 Section 27") == (
        "Contract Act 1872 Section 27"
    )
    assert voice_svc._clean_transcript_text(
        "আমার চাকরি থেকে নোটিশ ছাড়া বরখাস্ত করেছে"
    ) == "আমার চাকরি থেকে নোটিশ ছাড়া বরখাস্ত করেছে"


def test_gemini_stt_prompt_has_no_full_example_questions():
    auto_prompt = voice_svc._build_gemini_stt_prompt(None)
    assert "employer notice" not in auto_prompt
    assert "cheque dishonour" not in auto_prompt
    assert "no clear human speech" in auto_prompt


@pytest.mark.asyncio
async def test_transcribe_audio_does_not_retry_on_whisper_no_speech(monkeypatch):
    monkeypatch.setattr(voice_svc.settings, "STT_PROVIDER", "groq")
    monkeypatch.setattr(voice_svc.settings, "GROQ_API_KEY", "test-groq-key")
    monkeypatch.setattr(voice_svc.settings, "GEMINI_API_KEY", "test-gemini-key")

    mock_groq_create = AsyncMock(
        return_value=SimpleNamespace(
            text="বাংলাদেশের আইন ধারা চুক্তি মামলা",
            language="bn",
            segments=[
                {
                    "text": "বাংলাদেশের আইন ধারা চুক্তি মামলা",
                    "no_speech_prob": 0.91,
                    "avg_logprob": -1.15,
                    "compression_ratio": 1.1,
                }
            ],
        )
    )
    mock_groq_client = MagicMock()
    mock_groq_client.__aenter__ = AsyncMock(return_value=mock_groq_client)
    mock_groq_client.__aexit__ = AsyncMock(return_value=None)
    mock_groq_client.audio.transcriptions.create = mock_groq_create
    monkeypatch.setattr(voice_svc, "AsyncGroq", MagicMock(return_value=mock_groq_client))

    mock_gen = AsyncMock(return_value=SimpleNamespace(text="should not be called"))
    mock_gemini_client = MagicMock()
    mock_gemini_client.aio.models.generate_content = mock_gen
    monkeypatch.setattr(
        voice_svc,
        "genai",
        SimpleNamespace(Client=MagicMock(return_value=mock_gemini_client)),
    )

    res = await voice_svc.transcribe_audio(
        b"OggS" + b"\x00" * 256,
        filename="silence.webm",
        content_type="audio/webm",
        language="auto",
    )
    assert res["text"] == ""
    assert res["provider"] == "groq"
    assert mock_groq_create.await_count == 1
    mock_gen.assert_not_awaited()


@pytest.mark.asyncio
async def test_transcribe_audio_skips_silent_wav_before_calling_providers(monkeypatch):
    import wave

    monkeypatch.setattr(voice_svc.settings, "GROQ_API_KEY", "test-groq-key")
    monkeypatch.setattr(voice_svc.settings, "GEMINI_API_KEY", "test-gemini-key")

    mock_groq_create = AsyncMock()
    mock_groq_client = MagicMock()
    mock_groq_client.__aenter__ = AsyncMock(return_value=mock_groq_client)
    mock_groq_client.__aexit__ = AsyncMock(return_value=None)
    mock_groq_client.audio.transcriptions.create = mock_groq_create
    monkeypatch.setattr(voice_svc, "AsyncGroq", MagicMock(return_value=mock_groq_client))

    mock_gen = AsyncMock()
    mock_gemini_client = MagicMock()
    mock_gemini_client.aio.models.generate_content = mock_gen
    monkeypatch.setattr(
        voice_svc,
        "genai",
        SimpleNamespace(Client=MagicMock(return_value=mock_gemini_client)),
    )

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(b"\x00\x00" * 8000)

    res = await voice_svc.transcribe_audio(
        buf.getvalue(),
        filename="silent.wav",
        content_type="audio/wav",
        language="auto",
    )
    assert res["text"] == ""
    assert res["provider"] == "local-vad"
    mock_groq_create.assert_not_awaited()
    mock_gen.assert_not_awaited()


