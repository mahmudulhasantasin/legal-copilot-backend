"""Shared Bangladeshi mobile number normalization and validation helpers."""

from __future__ import annotations

import re
from typing import Optional

_BD_PHONE_RE = re.compile(r"^01[3-9]\d{8}$")


def normalize_bd_phone(raw: Optional[str]) -> Optional[str]:
    """Normalize a Bangladeshi phone string into local 11-digit format (01XXXXXXXXX)."""
    if not raw:
        return None
    cleaned = re.sub(r"[\s\-()]", "", raw.strip())
    if cleaned.startswith("+880"):
        cleaned = "0" + cleaned[4:]
    elif cleaned.startswith("00880"):
        cleaned = "0" + cleaned[5:]
    elif cleaned.startswith("880"):
        cleaned = "0" + cleaned[3:]
    elif cleaned.startswith("1") and len(cleaned) == 10:
        cleaned = "0" + cleaned
    return cleaned or None


def is_valid_bd_phone(phone: Optional[str]) -> bool:
    """Return True if phone is a valid normalized Bangladeshi mobile number."""
    return bool(phone and _BD_PHONE_RE.fullmatch(phone))


def clean_display_phone(raw: Optional[str]) -> Optional[str]:
    """
    Return a valid normalized phone for API responses, or None for legacy garbage
    values (e.g. Swagger UI's literal `"string"` saved in older records).
    """
    normalized = normalize_bd_phone(raw)
    if is_valid_bd_phone(normalized):
        return normalized
    return None


def validate_optional_bd_phone(raw: Optional[str]) -> Optional[str]:
    """Validate an optional phone input field, normalizing valid BD numbers."""
    if raw is None or not raw.strip():
        return None
    normalized = normalize_bd_phone(raw)
    if not is_valid_bd_phone(normalized):
        raise ValueError("Please enter a valid Bangladeshi mobile number (e.g. 017XXXXXXXX).")
    return normalized
