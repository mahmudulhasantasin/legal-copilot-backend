"""
Bounded upload reading, magic-byte validation, active-content/zip-bomb checks,
and optional ClamAV INSTREAM scanning (SEC-DOS-01 / SEC-INJ-01 / SEC-UPLOAD-01).
"""

import asyncio
import io
import logging
import re
import struct
import zipfile

from fastapi import HTTPException, UploadFile

from app.config import settings

logger = logging.getLogger(__name__)

CHUNK_SIZE = 1024 * 1024  # read 1 MB at a time

# ZIP / DOCX decompression limits to prevent zip bombs
_MAX_ZIP_ENTRIES = 1000
_MAX_ZIP_UNCOMPRESSED_BYTES = 50 * 1024 * 1024  # 50 MB
_MAX_ZIP_RATIO = 100.0
_DANGEROUS_ZIP_EXTS = (".exe", ".dll", ".bat", ".cmd", ".ps1", ".vbs", ".vbe", ".js", ".jse", ".scr", ".com", ".msi")

# PDF dictionary keys indicative of active scripts or launch actions
_DANGEROUS_PDF_RE = re.compile(
    rb"(?:/(?:JavaScript|Launch|RichMedia|SubmitForm)(?=[\s\[<(/])|/JS(?=[\s<(/]))"
)

# Leading-byte signatures per extension.
MAGIC_SIGNATURES = {
    ".pdf": [b"%PDF"],
    ".jpg": [b"\xFF\xD8\xFF"],
    ".jpeg": [b"\xFF\xD8\xFF"],
    ".png": [b"\x89PNG\r\n\x1a\n"],
    ".webp": [b"RIFF"],
    ".doc": [b"\xD0\xCF\x11\xE0\xA1\xB1\x1A\xE1", b"PK\x03\x04"],  # OLE2 or zip-wrapped
    ".docx": [b"PK\x03\x04", b"\xD0\xCF\x11\xE0\xA1\xB1\x1A\xE1"],
}

# Server-canonical MIME types mapped from verified extensions (never trust client Content-Type).
SAFE_MIME_BY_EXT = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".doc": "application/msword",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".txt": "text/plain; charset=utf-8",
    ".md": "text/markdown; charset=utf-8",
}


def resolve_safe_content_type(ext: str) -> str:
    """Return a canonical, safe Content-Type derived from the verified extension."""
    return SAFE_MIME_BY_EXT.get(ext.lower(), "application/octet-stream")


def _too_large_detail(over_bytes: int, max_bytes: int) -> str:
    return (
        f"File too large. Max {max_bytes // (1024 * 1024)}MB allowed. "
        f"Your file: {round(over_bytes / (1024 * 1024), 1)}MB."
    )


async def read_upload_limited(file: UploadFile, max_bytes: int) -> bytes:
    """Read an UploadFile in chunks, raising HTTP 413 as soon as max_bytes is exceeded."""
    declared = getattr(file, "size", None)
    if declared and declared > max_bytes:
        raise HTTPException(413, _too_large_detail(declared, max_bytes))

    buf = bytearray()
    while True:
        chunk = await file.read(CHUNK_SIZE)
        if not chunk:
            break
        buf.extend(chunk)
        if len(buf) > max_bytes:
            raise HTTPException(413, _too_large_detail(len(buf), max_bytes))
    return bytes(buf)


def verify_magic_bytes(data: bytes, ext: str) -> bool:
    """True if the file's leading bytes match the claimed extension."""
    ext_low = ext.lower()
    if ext_low == ".webp":
        return len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP"
    if ext_low in (".txt", ".md"):
        return b"\x00" not in data[:8192]

    sigs = MAGIC_SIGNATURES.get(ext_low)
    if not sigs:
        return True
    return any(data[: len(s)] == s for s in sigs)


def inspect_upload_safety(data: bytes, ext: str) -> None:
    """Reject zip bombs, embedded macros/executables in DOCX, and active JS/Launch in PDF."""
    ext_low = ext.lower()

    if ext_low in (".docx", ".doc") and data[:4] == b"PK\x03\x04":
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                infos = zf.infolist()
                if len(infos) > _MAX_ZIP_ENTRIES:
                    raise HTTPException(400, "Document archive contains too many entries.")
                total_uncompressed = 0
                for info in infos:
                    if info.file_size < 0:
                        raise HTTPException(400, "Invalid archive entry size.")
                    total_uncompressed += info.file_size
                    if total_uncompressed > _MAX_ZIP_UNCOMPRESSED_BYTES:
                        raise HTTPException(400, "Document archive expands beyond safe size limits.")
                    name_low = info.filename.lower()
                    if "vbaproject.bin" in name_low or name_low.endswith(_DANGEROUS_ZIP_EXTS):
                        raise HTTPException(400, "Macros or executable content inside documents are not permitted.")
                    if name_low.startswith("word/embeddings/") and name_low.endswith(".bin"):
                        raise HTTPException(400, "Embedded binary payloads inside documents are not permitted.")
                if len(data) > 0 and (total_uncompressed / max(len(data), 1)) > _MAX_ZIP_RATIO:
                    raise HTTPException(400, "Suspicious compression ratio detected in document archive.")
        except HTTPException:
            raise
        except zipfile.BadZipFile:
            raise HTTPException(400, "Corrupted or invalid DOCX archive.")

    if ext_low == ".pdf":
        if _DANGEROUS_PDF_RE.search(data):
            raise HTTPException(
                400,
                "PDF contains active JavaScript, Launch, or Form actions which are blocked for security.",
            )


async def scan_bytes_with_clamav(data: bytes) -> None:
    """Scan bytes with clamd TCP INSTREAM protocol when CLAMAV_ENABLED=True."""
    if not getattr(settings, "CLAMAV_ENABLED", False):
        return

    host = getattr(settings, "CLAMAV_HOST", "127.0.0.1")
    port = int(getattr(settings, "CLAMAV_PORT", 3310))
    required = bool(getattr(settings, "CLAMAV_REQUIRED", False))

    writer = None
    try:
        reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout=5.0)
        writer.write(b"zINSTREAM\0")
        offset = 0
        chunk_len = 65536
        while offset < len(data):
            chunk = data[offset : offset + chunk_len]
            writer.write(struct.pack(">I", len(chunk)) + chunk)
            offset += len(chunk)
        writer.write(struct.pack(">I", 0))
        await writer.drain()

        reply = await asyncio.wait_for(reader.read(4096), timeout=15.0)
        decoded = reply.decode("utf-8", errors="replace").rstrip("\x00").strip()
        if "FOUND" in decoded:
            logger.warning(f"[ClamAV] Malware detected in upload: {decoded}")
            raise HTTPException(400, "Upload rejected: malware signature detected.")
        if not decoded.endswith("OK"):
            logger.warning(f"[ClamAV] Unexpected scanner reply: {decoded}")
            if required:
                raise HTTPException(503, "Antivirus scanner returned an unexpected response.")
    except HTTPException:
        raise
    except Exception as exc:
        logger.warning(f"[ClamAV] Scanner unavailable ({host}:{port}): {exc}")
        if required:
            raise HTTPException(503, "Antivirus scanning service is currently unavailable.")
    finally:
        if writer is not None:
            try:
                writer.close()
                await writer.wait_closed()
            except Exception:
                pass


async def validate_and_scan_upload(
    data: bytes,
    ext: str,
    *,
    empty_detail: str = "The uploaded file is empty.",
    mismatch_detail: str = "File content does not match its extension. Upload rejected.",
) -> str:
    """Run non-empty, magic-byte, structural safety, and optional ClamAV checks.

    Returns the server-canonical safe Content-Type for the verified extension.
    """
    if len(data) == 0:
        raise HTTPException(400, empty_detail)
    if not verify_magic_bytes(data, ext):
        raise HTTPException(400, mismatch_detail)
    inspect_upload_safety(data, ext)
    await scan_bytes_with_clamav(data)
    return resolve_safe_content_type(ext)
