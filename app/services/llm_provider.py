import logging
import os
import threading
from typing import Any, List, Optional
from langchain_core.callbacks.manager import CallbackManagerForLLMRun
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import BaseMessage
from langchain_core.outputs import ChatResult
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_groq import ChatGroq
from langchain_openai import ChatOpenAI
from app.config import settings

logger = logging.getLogger(__name__)

_LLM_CACHE: dict[tuple[Any, ...], BaseChatModel] = {}
_LLM_CACHE_LOCK = threading.Lock()
_LLM_CACHE_MAX_ENTRIES = 16


def clear_llm_cache() -> None:
    """Clear cached LLM provider chains (useful in tests or config reloads)."""
    with _LLM_CACHE_LOCK:
        _LLM_CACHE.clear()


class CustomFallbackLLM(BaseChatModel):
    """
    Primary LLM wrapper with automatic fallback (429, 404, timeout, 503) to the secondary provider.
    """
    primary: Any
    fallback: Any
    primary_name: str = "Primary"
    fallback_name: str = "Fallback"

    @property
    def _llm_type(self) -> str:
        return "custom_fallback_llm"

    def _generate(
        self,
        messages: List[BaseMessage],
        stop: Optional[List[str]] = None,
        run_manager: Optional[CallbackManagerForLLMRun] = None,
        **kwargs: Any,
    ) -> ChatResult:
        try:
            return self.primary._generate(messages, stop=stop, run_manager=run_manager, **kwargs)
        except Exception as e:
            logger.warning(f"[LLM Fallback] Primary LLM ({self.primary_name}) failed in sync call: {e}. Switching to {self.fallback_name}...")
            return self.fallback._generate(messages, stop=stop, run_manager=run_manager, **kwargs)

    async def _agenerate(
        self,
        messages: List[BaseMessage],
        stop: Optional[List[str]] = None,
        run_manager: Optional[Any] = None,
        **kwargs: Any,
    ) -> ChatResult:
        try:
            return await self.primary._agenerate(messages, stop=stop, run_manager=run_manager, **kwargs)
        except Exception as e:
            logger.warning(f"[LLM Fallback] Primary LLM ({self.primary_name}) failed in async call: {e}. Switching to {self.fallback_name}...")
            return await self.fallback._agenerate(messages, stop=stop, run_manager=run_manager, **kwargs)

    @property
    def _identifying_params(self) -> dict:
        return {"primary": self.primary_name, "fallback": self.fallback_name}


def _chain_llms(providers: List[tuple[str, Any]]) -> Optional[BaseChatModel]:
    """Chains multiple LLM providers together using CustomFallbackLLM."""
    if not providers:
        return None
    if len(providers) == 1:
        return providers[0][1]

    curr_name, curr_llm = providers[-1]
    for name, llm in reversed(providers[:-1]):
        curr_llm = CustomFallbackLLM(
            primary=llm,
            fallback=curr_llm,
            primary_name=name,
            fallback_name=curr_name,
        )
        curr_name = f"{name}->{curr_name}"
    return curr_llm


def _resolve_key(name: str, fallback_env: Optional[str] = None) -> str:
    val = getattr(settings, name, None)
    if val is not None:
        return str(val).strip()
    if fallback_env:
        fb = os.getenv(fallback_env)
        if fb is not None:
            return str(fb).strip()
    return (os.getenv(name) or "").strip()


def get_gemini_proxy_config() -> tuple[Optional[str], Optional[dict[str, str]]]:
    """Return optional `(base_url, extra_headers)` for routing Gemini via a regional proxy."""
    base_url = _resolve_key("GEMINI_BASE_URL").rstrip("/") or None
    secret = _resolve_key("GEMINI_PROXY_SECRET")
    headers = {"x-proxy-secret": secret} if (base_url and secret) else None
    return base_url, headers


def get_llm(prefer_chat_model: bool = False) -> BaseChatModel:
    """
    Returns the production LLM with multi-tier automatic fallback.
    Supported providers:
      1. Gemini: Google Gemini API (gemini-3.5-flash-lite -> gemini-3-flash-preview -> gemini-3.1-flash-lite)
      2. Groq: Groq Cloud API (qwen/qwen3.8-27b)
      3. ZAI: Zhipu AI / GLM OpenAI-compatible API (last-resort fallback)
    """
    gemini_key = _resolve_key("GEMINI_API_KEY", fallback_env="GOOGLE_API_KEY")
    gemini_m1 = (
        _resolve_key("GEMINI_PRIMARY_MODEL")
        or _resolve_key("GEMINI_MODEL")
        or "gemini-3.5-flash-lite"
    )
    gemini_m2 = _resolve_key("GEMINI_SECONDARY_MODEL") or "gemini-3-flash-preview"
    gemini_m3 = _resolve_key("GEMINI_TERTIARY_MODEL") or "gemini-3.1-flash-lite"
    groq_key = _resolve_key("GROQ_API_KEY")
    openrouter_key = _resolve_key("OPENROUTER_API_KEY")
    openrouter_base_url = _resolve_key("OPENROUTER_BASE_URL") or "https://openrouter.ai/api/v1"
    openrouter_model = _resolve_key("OPENROUTER_MODEL") or "meta/muse-ember-1.1:free"
    zai_key = _resolve_key("ZAI_API_KEY")
    zai_base_url = _resolve_key("ZAI_BASE_URL") or "https://open.bigmodel.cn/api/paas/v4/"
    zai_model = _resolve_key("ZAI_MODEL") or "glm-4.5-flash"
    disable_thinking_raw = getattr(settings, "ZAI_DISABLE_THINKING", None)
    if disable_thinking_raw is None:
        disable_thinking_raw = os.getenv("ZAI_DISABLE_THINKING", "true")
    disable_thinking = (
        disable_thinking_raw
        if isinstance(disable_thinking_raw, bool)
        else str(disable_thinking_raw).strip().lower() in ("1", "true", "yes", "on")
    )
    groq_max_tokens = int(getattr(settings, "GROQ_MAX_TOKENS", 0) or 0) or int(
        os.getenv("GROQ_MAX_TOKENS", "950")
    )
    primary_pref = _resolve_key("PRIMARY_LLM").lower()
    gemini_base_url, gemini_proxy_headers = get_gemini_proxy_config()

    cache_key = (
        bool(prefer_chat_model),
        gemini_key,
        gemini_m1,
        gemini_m2,
        gemini_m3,
        gemini_base_url,
        tuple(sorted(gemini_proxy_headers.items())) if gemini_proxy_headers else None,
        groq_key,
        groq_max_tokens,
        openrouter_key,
        openrouter_base_url,
        openrouter_model,
        zai_key,
        zai_base_url,
        zai_model,
        disable_thinking,
        primary_pref,
    )
    with _LLM_CACHE_LOCK:
        cached = _LLM_CACHE.get(cache_key)
        if cached is not None:
            return cached

    gemini_llm = None
    openrouter_llm = None
    zai_llm = None
    groq_llm = None

    # 1. Gemini (3-tier auto-fallback waterfall: 3.5-flash-lite -> 3-flash-preview -> 3.1-flash-lite)
    if gemini_key:
        try:
            gemini_chain_list = []
            seen_models = set()
            for m_name in [gemini_m1, gemini_m2, gemini_m3]:
                if m_name and m_name not in seen_models:
                    seen_models.add(m_name)
                    gemini_kwargs: dict[str, Any] = {
                        "model": m_name,
                        "google_api_key": gemini_key,
                        "temperature": 0.1,
                        "max_output_tokens": 8000,
                        "max_retries": 1,
                        "timeout": 60.0,
                    }
                    if gemini_base_url:
                        gemini_kwargs["base_url"] = gemini_base_url
                    if gemini_proxy_headers:
                        gemini_kwargs["additional_headers"] = gemini_proxy_headers
                    m_llm = ChatGoogleGenerativeAI(**gemini_kwargs)
                    gemini_chain_list.append((f"Gemini({m_name})", m_llm))

            gemini_llm = _chain_llms(gemini_chain_list)
            logger.info(
                "Gemini multi-tier waterfall initialized: %s (instant switch on busy/503).",
                " -> ".join(m[0] for m in gemini_chain_list),
            )
        except Exception as exc:
            logger.warning(f"Failed to initialize Gemini: {exc}")
    else:
        logger.warning("GEMINI_API_KEY is not configured in environment or settings.")

    # 2. OpenRouter (Meta Muse Ember 1.1 free fallback; needs >=4000 max_tokens for reasoning + answer)
    if openrouter_key:
        try:
            openrouter_llm = ChatOpenAI(
                model=openrouter_model,
                api_key=openrouter_key,
                base_url=openrouter_base_url,
                temperature=0.1,
                max_tokens=4096,
                max_retries=1,
                timeout=45.0,
            )
            logger.info("OpenRouter fallback LLM initialized (%s).", openrouter_model)
        except Exception as exc:
            logger.warning(f"Failed to initialize OpenRouter: {exc}")

    # 3. ZAI (Zhipu AI / GLM OpenAI-compatible)
    if zai_key:
        try:
            zai_kwargs = {
                "model": zai_model,
                "api_key": zai_key,
                "base_url": zai_base_url,
                "temperature": 0.1,
                "max_tokens": 4096,
                "max_retries": 0,
                "timeout": 30.0,
            }
            if disable_thinking:
                # Disabling thinking stops internal reasoning tokens, eliminating 11s-57s latency spikes
                zai_kwargs["extra_body"] = {"thinking": {"type": "disabled"}}

            zai_llm = ChatOpenAI(**zai_kwargs)
            logger.info(f"ZAI ({zai_model}) LLM initialized successfully (thinking_disabled={disable_thinking}).")
        except Exception as exc:
            logger.warning(f"Failed to initialize ZAI: {exc}")
    else:
        logger.warning("ZAI_API_KEY is not configured in environment or settings.")

    # 3. Groq
    if groq_key:
        try:
            groq_llm = ChatGroq(
                model="qwen/qwen3.8-27b",
                api_key=groq_key,
                temperature=0.1,
                # Groq free tier enforces an OUTPUT tokens-per-minute (OTPM) cap of 1000:
                # requesting max_tokens=2000 made EVERY fallback request fail with
                # 429 "Request too large ... OTPM: Limit 1000, Requested 2000" (observed
                # live in the 2026-11-15 benchmark runs). Keep 950 so Groq stays a usable
                # small-request fallback; large outputs are served by Z.ai (4096) first.
                max_tokens=groq_max_tokens,
                reasoning_effort="none",
                max_retries=1,
                timeout=45.0,
            )
            logger.info("Groq fallback LLM initialized successfully (max_tokens=%s).", groq_max_tokens)
        except Exception as exc:
            logger.warning(f"Failed to initialize Groq: {exc}")
    else:
        logger.warning("GROQ_API_KEY is not configured in environment or settings.")

    # Determine provider priority order
    available = {}
    if gemini_llm:
        available["gemini"] = ("Gemini", gemini_llm)
    if openrouter_llm:
        available["openrouter"] = ("OpenRouter(Muse)", openrouter_llm)
    if zai_llm:
        available["zai"] = ("ZAI", zai_llm)
    if groq_llm:
        available["groq"] = ("Groq", groq_llm)

    if not available:
        raise ValueError("Neither GEMINI_API_KEY, OPENROUTER_API_KEY, ZAI_API_KEY, nor GROQ_API_KEY is configured!")

    providers_list = []
    # Primary model selection: Gemini is default primary unless explicitly overridden by PRIMARY_LLM
    if primary_pref == "openrouter" and "openrouter" in available:
        providers_list.append(available.pop("openrouter"))
    elif primary_pref == "zai" and "zai" in available:
        providers_list.append(available.pop("zai"))
    elif primary_pref == "groq" and "groq" in available:
        providers_list.append(available.pop("groq"))
    elif "gemini" in available:
        providers_list.append(available.pop("gemini"))

    # Append remaining available fallback providers in order:
    # Gemini -> OpenRouter(Muse) -> Groq -> ZAI (documented last resort;
    # previously ZAI was stranded unreachable unless it was the only provider).
    for key in ("gemini", "openrouter", "groq", "zai"):
        if key in available:
            providers_list.append(available.pop(key))

    chain = _chain_llms(providers_list)
    with _LLM_CACHE_LOCK:
        if len(_LLM_CACHE) >= _LLM_CACHE_MAX_ENTRIES:
            _LLM_CACHE.clear()
        _LLM_CACHE[cache_key] = chain
    return chain


def get_chat_llm() -> BaseChatModel:
    """Returns the LLM configured for legal chat (Gemini primary -> Groq fallback -> ZAI last-resort fallback)."""
    return get_llm()
