"""Isolated subprocess document parser for untrusted uploads (SEC-UPLOAD-01).

Runs `extract_text_from_file` in a fresh Python child process with a stripped
environment (no DB credentials, JWT secrets, Supabase keys, or LLM keys) and
a strict wall-clock timeout so malformed PDF/DOCX inputs cannot access server
secrets or crash the main Uvicorn worker.
"""

import asyncio
import contextlib
import json
import logging
import os
import shutil
import sys
import tempfile
import uuid

from app.config import settings
from app.services.ingestion import extract_text_from_file

logger = logging.getLogger(__name__)

_SAFE_ENV_KEYS = (
    "PATH",
    "SYSTEMROOT",
    "COMSPEC",
    "WINDIR",
    "TEMP",
    "TMP",
    "TMPDIR",
    "LANG",
    "LC_ALL",
    "POPPLER_PATH",
    "GOOGLE_APPLICATION_CREDENTIALS",
)


def _build_stripped_env() -> dict[str, str]:
    env = {"PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1"}
    for key in _SAFE_ENV_KEYS:
        val = os.environ.get(key)
        if val:
            env[key] = val
    return env


async def extract_text_sandboxed(
    filename: str,
    content: bytes,
    include_page_markers: bool = False,
) -> str:
    """Extract text inside an isolated subprocess when SANDBOX_PARSER_ENABLED=True."""
    if not getattr(settings, "SANDBOX_PARSER_ENABLED", True):
        return await extract_text_from_file(
            filename, content, include_page_markers=include_page_markers
        )

    ext = os.path.splitext(os.path.basename(filename or ""))[1].lower() or ".bin"
    temp_dir = tempfile.mkdtemp(prefix="cm_sandbox_")
    payload_path = os.path.join(temp_dir, f"{uuid.uuid4().hex}{ext}")
    timeout_s = max(10, int(getattr(settings, "SANDBOX_PARSER_TIMEOUT_S", 90)))

    try:
        with open(payload_path, "wb") as fh:
            fh.write(content)

        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "app.services.sandbox_parser",
            payload_path,
            "1" if include_page_markers else "0",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=_build_stripped_env(),
            cwd=os.getcwd(),
        )
        try:
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout_s)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            raise ValueError("Document parsing timed out in isolated sandbox.")

        out_text = stdout.decode("utf-8", errors="replace").strip()
        json_line = ""
        for line in reversed(out_text.splitlines()):
            s = line.strip()
            if s.startswith("{") and s.endswith("}"):
                json_line = s
                break

        if proc.returncode != 0:
            err_msg = ""
            if json_line:
                try:
                    parsed_err = json.loads(json_line)
                    err_msg = parsed_err.get("error", "")
                    if parsed_err.get("kind") == "ValueError" and err_msg:
                        raise ValueError(err_msg)
                except json.JSONDecodeError:
                    pass
            stderr_msg = stderr.decode("utf-8", errors="replace").strip()
            logger.warning(f"[SandboxParser] Child failed (rc={proc.returncode}): {err_msg or stderr_msg}")
            raise RuntimeError(err_msg or stderr_msg or "Isolated parser process failed.")

        if not json_line:
            raise RuntimeError("Isolated parser returned no JSON payload.")
        result = json.loads(json_line)
        return str(result.get("text", ""))
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


async def _cli_main() -> int:
    if len(sys.argv) < 3:
        print(json.dumps({"kind": "RuntimeError", "error": "Invalid arguments"}))
        return 2
    file_path = sys.argv[1]
    include_markers = sys.argv[2] == "1"
    try:
        with open(file_path, "rb") as fh:
            raw_bytes = fh.read()
        with contextlib.redirect_stdout(sys.stderr):
            text = await extract_text_from_file(
                os.path.basename(file_path),
                raw_bytes,
                include_page_markers=include_markers,
            )
        print(json.dumps({"text": text}, ensure_ascii=False))
        return 0
    except ValueError as ve:
        print(json.dumps({"kind": "ValueError", "error": str(ve)}, ensure_ascii=False))
        return 1
    except Exception as exc:
        print(json.dumps({"kind": exc.__class__.__name__, "error": str(exc)}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(_cli_main()))
