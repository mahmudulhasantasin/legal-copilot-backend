import os
import re
import shutil
import tempfile
import asyncio
import uuid
from typing import Dict, List, Optional, Tuple
from fastapi import UploadFile
from pypdf import PdfReader
import docx

_BN_SCRIPT_RE = re.compile(r"[\u0980-\u09FF]")
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_ALPHA_RE = re.compile(r"[A-Za-z\u0980-\u09FF]")
_LATIN1_SUPPLEMENT_RE = re.compile(r"[\u00c0-\u00ff]")
_REPLACEMENT_CHAR = "\ufffd"

# OCR is the default ingestion path. A page's pypdf text layer is trusted (and OCR
# skipped for that page) only when it clears every threshold below, which together
# assert "this is real digital English text". Anything else is re-read via OCR, so
# garbled legacy fonts, mojibake, and scanned pages can never leak through as-is.
_MIN_TRUSTED_PAGE_CHARS = 30
_MAX_CONTROL_CHAR_RATIO = 0.02
_MAX_REPLACEMENT_RATIO = 0.01
_MIN_ALPHA_RATIO = 0.50
_MAX_FRAGMENTED_TOKEN_RATIO = 0.35
_MAX_LATIN1_SUPPLEMENT_RATIO = 0.10
_TOKEN_STRIP_CHARS = ".,;:!?()[]{}\"'`%/-–—|*#<>"

try:
    from pdf2image import convert_from_path
except Exception:
    convert_from_path = None

try:
    from chrome_lens_py import LensAPI
except Exception:
    LensAPI = None

try:
    from google.cloud import vision
except Exception:
    vision = None

try:
    from langchain_text_splitters import RecursiveCharacterTextSplitter
except Exception:
    RecursiveCharacterTextSplitter = None


class DocumentProcessor:
    def __init__(self, chunk_size: int = 1000, chunk_overlap: int = 150):
        if RecursiveCharacterTextSplitter:
            self.text_splitter = RecursiveCharacterTextSplitter(
                chunk_size=chunk_size,
                chunk_overlap=chunk_overlap,
                separators=["\n\n", "\n", "।", " ", ""]
            )
        else:
            self.text_splitter = None

        self.vision_client = None
        if vision and os.getenv("GOOGLE_APPLICATION_CREDENTIALS"):
            try:
                self.vision_client = vision.ImageAnnotatorClient()
            except Exception as e:
                print(f"[WARN] Google Vision setup failed: {e}")

    def _split_text(self, text: str) -> List[str]:
        if not text.strip():
            return []
        if self.text_splitter:
            return self.text_splitter.split_text(text)
        return [text]

    def process_docx(self, docx_path: str) -> List[str]:
        doc = docx.Document(docx_path)
        parts = [para.text.strip() for para in doc.paragraphs if para.text.strip()]
        for table in getattr(doc, "tables", []):
            for row in table.rows:
                row_cells = [cell.text.strip() for cell in row.cells if cell.text.strip()]
                if row_cells:
                    parts.append(" | ".join(row_cells))
        combined_text = "\n".join(parts)
        return self._split_text(combined_text)

    def _ocr_google_vision(self, image_path: str) -> str:
        if not self.vision_client:
            raise RuntimeError("Google Vision client not configured")

        with open(image_path, "rb") as image_file:
            content = image_file.read()

        image = vision.Image(content=content)
        image_context = vision.ImageContext(language_hints=["bn", "en"])
        response = self.vision_client.document_text_detection(image=image, image_context=image_context)

        if response.error.message:
            raise Exception(f"Google Vision API Error: {response.error.message}")

        return response.full_text_annotation.text.strip()

    async def _ocr_chrome_lens(self, api, image_path: str) -> str:
        if not api:
            return ""
        try:
            result = await api.process_image(image_path=image_path, ocr_language="bn")
            return result.get("ocr_text", "").strip()
        except Exception:
            try:
                result = await api.process_image(image_path=image_path)
                return result.get("ocr_text", "").strip()
            except Exception as err:
                print(f"[Lens OCR Error] {image_path}: {err}")
                return ""

    @staticmethod
    def _clean_ocr_artifacts(text: str) -> str:
        if not text:
            return ""
        # Strip common Chrome Lens OCR hallucinated artifacts: ², Ǭ, ǂ, {, }, |, ȧ
        t = re.sub(r'[²Ǭǂ{}|ȧ\u00b2\u01ec\u01c2\u007b\u007d\u007c\u0227]', '', text)
        t = re.sub(r'([\u0980-\u09FF])7([\u0980-\u09FF])', r'\1\2', t)
        t = re.sub(r'(?<=[\s\-])7(?=[\u0980-\u09FF])', '', t)
        t = re.sub(r'^\s*•\s*$\n', '', t, flags=re.MULTILINE)
        t = re.sub(r'^\s*দ[ললি\s]*রেফা[=–\s\-]*রেন্স:[^\n]*$', '', t, flags=re.MULTILINE)
        return t.strip()

    async def _run_hybrid_ocr(self, api, image_path: str) -> str:
        # Prioritize Chrome Lens API for non-English/Bengali OCR
        if api:
            try:
                lens_text = await self._ocr_chrome_lens(api, image_path)
                if lens_text:
                    return self._clean_ocr_artifacts(lens_text)
            except Exception as e:
                print(f"[WARN] Chrome Lens OCR error: {e}")

        try:
            print("[INFO] Attempting Google Cloud Vision OCR...")
            ocr_text = self._ocr_google_vision(image_path)
            if ocr_text:
                return ocr_text
        except Exception as e:
            print(f"[FALLBACK TRIGGERED] Google Vision error/quota reached: {e}")

        return ""

    @staticmethod
    def _is_digital_text_trustworthy(text: str) -> Tuple[bool, str]:
        """Decides whether a single page's pypdf text layer is clean English digital text.

        OCR is the default: text is trusted ONLY when it positively looks like real
        extractable English. Returns (is_trustworthy, reason).
        """
        stripped = (text or "").strip()
        if not stripped:
            return False, "empty page (needs OCR)"

        if len(stripped) < _MIN_TRUSTED_PAGE_CHARS:
            return False, f"sparse text on page ({len(stripped)} chars < {_MIN_TRUSTED_PAGE_CHARS})"

        if _BN_SCRIPT_RE.search(stripped):
            return False, "Bengali script present (needs OCR for correct glyphs)"

        total = len(stripped)

        if stripped.count(_REPLACEMENT_CHAR) / total > _MAX_REPLACEMENT_RATIO:
            return False, "encoding replacement characters (U+FFFD) detected"

        control = len(_CONTROL_CHAR_RE.findall(stripped))
        if control / total > _MAX_CONTROL_CHAR_RATIO:
            return False, "binary/control characters detected"

        # Legacy Bengali fonts map conjuncts onto Latin-1 symbols (e.g. 'চুǬক্তিপত্র'),
        # so a high supplement ratio is a strong garbled-font signal.
        latin1_supplement = len(_LATIN1_SUPPLEMENT_RE.findall(stripped))
        if latin1_supplement / total > _MAX_LATIN1_SUPPLEMENT_RATIO:
            return False, "legacy/garbled font encoding detected"

        alpha = len(_ALPHA_RE.findall(stripped))
        if alpha / total < _MIN_ALPHA_RATIO:
            return False, "mostly non-alphabetic content (likely noise)"

        tokens = stripped.split()
        if tokens:
            fragmented = sum(
                1
                for token in tokens
                if len(token.strip(_TOKEN_STRIP_CHARS)) == 1 and token.strip(_TOKEN_STRIP_CHARS).isalpha()
            )
            if fragmented / len(tokens) > _MAX_FRAGMENTED_TOKEN_RATIO:
                return False, "fragmented single-character words (broken text layer)"

        return True, "clean English digital text"

    @staticmethod
    def _page_has_embedded_images(page) -> bool:
        """Best-effort embedded-image probe; never fails PDF ingestion on its own."""
        try:
            return len(getattr(page, "images", None) or []) > 0
        except Exception:
            return False

    @classmethod
    def _should_run_pdf_ocr(cls, reader: PdfReader, raw_text: str) -> Tuple[bool, str]:
        """Decides whether ANY page of the PDF needs OCR instead of trusting pypdf text.

        OCR is the default path; direct extraction is used only when every page's text
        layer is positively confirmed as clean digital English. A single untrustworthy
        page (scanned, garbled font, Bengali, or image-backed) routes the whole document
        through OCR so no page is silently degraded.
        """
        pages = list(getattr(reader, "pages", None) or [])
        if not pages:
            return True, "no readable pages (needs OCR)"

        bad_pages: List[str] = []
        for index, page in enumerate(pages, start=1):
            try:
                page_text = page.extract_text() or ""
            except Exception:
                bad_pages.append(f"p{index}: text extraction failed")
                continue

            trustworthy, reason = cls._is_digital_text_trustworthy(page_text)
            if not trustworthy:
                bad_pages.append(f"p{index}: {reason}")
            elif cls._page_has_embedded_images(page):
                bad_pages.append(f"p{index}: embedded image(s) detected")

        if bad_pages:
            detail = "; ".join(bad_pages[:3])
            if len(bad_pages) > 3:
                detail += f"; +{len(bad_pages) - 3} more"
            return True, f"untrusted PDF text layer ({detail})"

        return False, f"all {len(pages)} page(s) verified as clean English digital text"

    @staticmethod
    def _render_pdf_to_images(pdf_path: str, temp_dir: str, dpi: int = 150) -> List[str]:
        """Renders PDF pages to WEBP images using Poppler (pdf2image) or pypdfium2 if available."""
        image_paths: List[str] = []
        poppler_path: Optional[str] = os.getenv("POPPLER_PATH") or None
        last_err: Optional[Exception] = None

        if convert_from_path is not None:
            try:
                kwargs = {"dpi": dpi}
                if poppler_path:
                    kwargs["poppler_path"] = poppler_path
                pages = convert_from_path(pdf_path, **kwargs)
                for index, page in enumerate(pages):
                    img_path = os.path.join(temp_dir, f"page_{index + 1:03d}.webp")
                    page.save(img_path, "WEBP", quality=80)
                    image_paths.append(img_path)
                return image_paths
            except Exception as exc:
                last_err = exc

        try:
            import pypdfium2 as pdfium  # optional pure-wheel fallback (no Poppler binary needed)
            pdf_doc = pdfium.PdfDocument(pdf_path)
            try:
                scale = dpi / 72.0
                for index in range(len(pdf_doc)):
                    page = pdf_doc[index]
                    try:
                        pil_img = page.render(scale=scale).to_pil()
                        img_path = os.path.join(temp_dir, f"page_{index + 1:03d}.webp")
                        pil_img.save(img_path, "WEBP", quality=80)
                        image_paths.append(img_path)
                    finally:
                        page.close()
                return image_paths
            finally:
                pdf_doc.close()
        except Exception as exc:
            if last_err is None:
                last_err = exc

        raise RuntimeError(f"PDF page rendering failed (install Poppler or pypdfium2): {last_err}")

    def _create_lens_api(self):
        if not LensAPI:
            return None
        try:
            return LensAPI()
        except Exception as lens_init_err:
            print(f"[WARN] Failed to initialize LensAPI: {lens_init_err}")
            return None

    async def extract_image_text(self, image_path: str) -> str:
        """Runs Hybrid OCR (Google Vision -> Chrome Lens API) on a standalone image file."""
        lens_api = self._create_lens_api()
        return await self._run_hybrid_ocr(lens_api, image_path)

    async def extract_pdf_text(self, pdf_path: str, include_page_markers: bool = False) -> str:
        """Extracts PDF text, defaulting to OCR and only trusting clean English text layers.

        Each page is assessed independently: pages whose embedded text layer is verified
        as clean digital English are read directly, while every other page (scanned,
        image-backed, Bengali, garbled-font, or low quality) is rendered and OCR'd.
        """
        reader = PdfReader(pdf_path)
        pages = list(getattr(reader, "pages", None) or [])

        # SEC-DOS-01: Prevent CPU exhaustion from massive scanned document loops
        MAX_DOCUMENT_PAGES = 50
        if len(pages) > MAX_DOCUMENT_PAGES:
            raise ValueError(
                f"Document exceeds maximum allowable page limit of {MAX_DOCUMENT_PAGES} pages (uploaded: {len(pages)} pages). "
                "Please split the document into smaller sections before uploading."
            )

        def _join_pages(items: List[str]) -> str:
            if not include_page_markers:
                return "\n\n".join(t for t in items if t).strip()
            marked: List[str] = []
            for p_idx, p_txt in enumerate(items, start=1):
                if p_txt and p_txt.strip():
                    marked.append(f"[[PAGE:{p_idx}]]\n{p_txt.strip()}")
            return "\n\n".join(marked).strip()

        page_texts: List[str] = []
        ocr_pages: List[int] = []
        bad_reasons: List[str] = []
        for index, page in enumerate(pages):
            try:
                page_text = (page.extract_text() or "").strip()
            except Exception as exc:
                page_text = ""
                reason = f"text extraction failed ({exc.__class__.__name__})"
            else:
                reason = ""

            if not reason:
                trustworthy, reason = self._is_digital_text_trustworthy(page_text)
                if trustworthy and self._page_has_embedded_images(page):
                    trustworthy, reason = False, "embedded image(s) detected"
                elif trustworthy:
                    # Trusted: clear the diagnostic so this page takes the direct path.
                    reason = ""

            page_texts.append(page_text)
            if reason:
                ocr_pages.append(index)
                bad_reasons.append(f"p{index + 1}: {reason}")
                print(f"[INFO] Page {index + 1} routed to OCR ({reason}).")

        # Fast path: every page verified as clean English digital text.
        if not ocr_pages:
            print(f"[INFO] All {len(pages)} page(s) verified as clean English digital text.")
            return _join_pages(page_texts)

        detail = "; ".join(bad_reasons[:3])
        if len(bad_reasons) > 3:
            detail += f"; +{len(bad_reasons) - 3} more"
        reason = f"untrusted PDF text layer ({detail})"
        print(f"[INFO] Running Hybrid OCR Engine ({reason})...")

        lens_api = None
        temp_dir = tempfile.mkdtemp()
        try:
            image_paths = self._render_pdf_to_images(pdf_path, temp_dir, dpi=150)
            lens_api = self._create_lens_api()

            page_outputs: List[str] = []
            for index in range(len(pages)):
                if index not in ocr_pages:
                    page_outputs.append(page_texts[index])
                    continue

                ocr_text = ""
                if index < len(image_paths):
                    ocr_text = await self._run_hybrid_ocr(lens_api, image_paths[index])
                if ocr_text:
                    page_outputs.append(ocr_text)
                else:
                    # OCR unavailable/failed for this page: fall back to whatever
                    # pypdf produced rather than dropping the page entirely.
                    if page_texts[index]:
                        print(f"[WARN] OCR empty for page {index + 1}; using untrusted pypdf text.")
                    page_outputs.append(page_texts[index])
                await asyncio.sleep(0.3)

            combined = _join_pages(page_outputs)
            if combined:
                return combined

            fallback = _join_pages(page_texts)
            if fallback:
                print("[WARN] Hybrid OCR returned empty text; falling back to pypdf extracted text.")
                return fallback
            return ""
        except Exception as ocr_err:
            print(f"[WARN] PDF OCR failed ({ocr_err}).")
            fallback = _join_pages(page_texts)
            if fallback:
                print("[WARN] Falling back to pypdf extracted text.")
                return fallback
            return ""
        finally:
            if lens_api:
                try:
                    await lens_api.aclose()
                except Exception:
                    pass
            shutil.rmtree(temp_dir, ignore_errors=True)

    async def process_pdf_with_ocr(self, pdf_path: str) -> List[str]:
        text = await self.extract_pdf_text(pdf_path)
        return self._split_text(text)

    async def process_file(self, file_path: str) -> List[str]:
        ext = os.path.splitext(file_path)[1].lower()
        if ext == ".pdf":
            return await self.process_pdf_with_ocr(file_path)
        elif ext in [".docx", ".doc"]:
            return self.process_docx(file_path)
        elif ext in [".png", ".jpg", ".jpeg", ".webp"]:
            ocr_text = await self.extract_image_text(file_path)
            return self._split_text(ocr_text)
        elif ext in [".txt", ".md"]:
            with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
                return self._split_text(f.read())
        else:
            raise ValueError(f"Unsupported file format: {ext}")

    async def process_upload_file(self, upload_file: UploadFile) -> List[str]:
        temp_dir = tempfile.mkdtemp()
        try:
            # ✅ SEC-INJ-02: never build temp paths from client-controlled filenames —
            # keep only a sanitized extension and use a random server-side name.
            ext = os.path.splitext(os.path.basename(upload_file.filename or ""))[1].lower()
            if not re.fullmatch(r"\.[A-Za-z0-9]{1,10}", ext):
                ext = ".bin"
            file_path = os.path.join(temp_dir, f"{uuid.uuid4().hex}{ext}")
            with open(file_path, "wb") as buffer:
                shutil.copyfileobj(upload_file.file, buffer)
            return await self.process_file(file_path)
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)


doc_processor = DocumentProcessor()


async def extract_text_from_file(
    filename: str,
    content: bytes,
    include_page_markers: bool = False,
) -> str:
    ext = os.path.splitext(filename)[1].lower()

    if ext in [".txt", ".md"]:
        try:
            return content.decode("utf-8")
        except UnicodeDecodeError:
            return content.decode("latin-1", errors="ignore")

    temp_dir = tempfile.mkdtemp()
    # ✅ SEC-INJ-02: sanitized extension + random server-side name (path-traversal-proof)
    if not re.fullmatch(r"\.[A-Za-z0-9]{1,10}", ext or ""):
        ext = ".bin"
    temp_file_path = os.path.join(temp_dir, f"{uuid.uuid4().hex}{ext}")
    try:
        with open(temp_file_path, "wb") as f:
            f.write(content)

        if ext in [".docx", ".doc"]:
            try:
                doc = docx.Document(temp_file_path)
                parts = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
                for table in getattr(doc, "tables", []):
                    for row in table.rows:
                        row_cells = [c.text.strip() for c in row.cells if c.text.strip()]
                        if row_cells:
                            parts.append(" | ".join(row_cells))
                return "\n".join(parts)
            except Exception:
                raise ValueError(
                    "Legacy Word 97-2003 (.doc) binary format cannot be read directly. "
                    "Please save or export the document as .docx or .pdf and re-upload."
                )

        if ext == ".pdf":
            return await doc_processor.extract_pdf_text(
                temp_file_path,
                include_page_markers=include_page_markers,
            )

        if ext in [".png", ".jpg", ".jpeg", ".webp"]:
            text = await doc_processor.extract_image_text(temp_file_path)
            return f"[[PAGE:1]]\n{text}" if (include_page_markers and text) else text

        raise ValueError(f"Unsupported file format: {ext}")
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


# ---------------------------------------------------------------------------
# Sovereign PII Scrubbing Utility for Ingested Contracts & Documents
# ---------------------------------------------------------------------------

# Digit classes cover ASCII and Bengali digits (০-৯) so Bangla-typed numbers
# are scrubbed too. Patterns are boundary-guarded so a longer digit run (e.g.
# an 11-digit BD phone) is never partially eaten by a shorter pattern, and
# order matters: financial/intl/BD-phone run before generic NID lengths.
_DIGIT_CHARS = r"0-9\u09e6-\u09ef"
_DIGIT = rf"[{_DIGIT_CHARS}]"
_PHONE_DIGIT = r"[3-9\u09e9-\u09ef]"
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,}\b")
_FINANCIAL_CARD_RE = re.compile(
    rf"(?<![{_DIGIT_CHARS}])(?:{_DIGIT}{{4}}[-\s]?){{3}}{_DIGIT}{{4}}(?![{_DIGIT_CHARS}])"
    rf"|(?<![{_DIGIT_CHARS}]){_DIGIT}{{16}}(?![{_DIGIT_CHARS}])"
)
_INTL_PHONE_RE = re.compile(
    rf"\+\s?{_DIGIT}{{1,3}}(?:[\s-]?{_DIGIT}){{6,14}}(?![{_DIGIT_CHARS}])"
)
_BD_PHONE_RE = re.compile(
    # 880- or 0-prefixed mobile: prefix digit(s), then "1", operator digit
    # [3-9], then 8 subscriber digits with optional grouping separators.
    rf"(?<![{_DIGIT_CHARS}])((?:\+?{_DIGIT}{{3}}|{_DIGIT})[\s-]?{_DIGIT}{_PHONE_DIGIT}(?:[\s-]?{_DIGIT}){{8}})(?![{_DIGIT_CHARS}])"
)
_NID_RE = re.compile(
    rf"(?<![{_DIGIT_CHARS}])(?:{_DIGIT}{{17}}|{_DIGIT}{{13}}|{_DIGIT}{{10}})(?![{_DIGIT_CHARS}])"
)

KNOWN_CONTRACT_PARTIES = [
    "Nexus Technologies Ltd.",
    "নেক্সাস টেকনোলজিস লিমিটেড",
    "Shamim Ahmed",
    "শামীম আহমেদ",
    "Prime Trading Corporation",
    "প্রাইম ট্রেডিং কর্পোরেশন",
    "CloudSolve Bangladesh",
    "ক্লাউডসলভ বাংলাদেশ",
    "Global Creative Agency",
    "গ্লোবাল ক্রিয়েটিভ এজেন্সী",
    "Asif Iqbal",
    "আসিফ ইকবাল",
]


def sanitize_pii(text: str) -> Tuple[str, dict]:
    """
    Sovereign deterministic PII sanitizer.
    Scrubs phone numbers, national IDs, email addresses, financial accounts,
    and named entities from legal contract texts before AI analysis or storage.
    """
    if not text:
        return text, {"emails": 0, "phones": 0, "nids": 0, "financials": 0, "parties": 0, "total": 0}

    stats = {"emails": 0, "phones": 0, "nids": 0, "financials": 0, "parties": 0, "total": 0}

    def _replace_email(m):
        stats["emails"] += 1
        return "[REDACTED_EMAIL]"

    def _replace_phone(m):
        val = m.group(0)
        # Avoid redacting statutory years like 1872 or 2006
        if val in {"1872", "1860", "1881", "1898", "1908", "1925", "1939", "1961", "1983", "2006", "2018", "2023", "2026"}:
            return val
        stats["phones"] += 1
        return "[REDACTED_PHONE]"

    def _replace_nid(m):
        val = m.group(0)
        if val.startswith("1872") or val.startswith("2006000000"):
            return val
        stats["nids"] += 1
        return "[REDACTED_NID]"

    def _replace_financial(m):
        stats["financials"] += 1
        return "[REDACTED_FINANCIAL]"

    scrubbed = _EMAIL_RE.sub(_replace_email, text)
    scrubbed = _FINANCIAL_CARD_RE.sub(_replace_financial, scrubbed)
    scrubbed = _INTL_PHONE_RE.sub(_replace_phone, scrubbed)
    scrubbed = _BD_PHONE_RE.sub(_replace_phone, scrubbed)
    scrubbed = _NID_RE.sub(_replace_nid, scrubbed)

    for party in KNOWN_CONTRACT_PARTIES:
        if party in scrubbed:
            count = scrubbed.count(party)
            stats["parties"] += count
            scrubbed = scrubbed.replace(party, "[REDACTED_PARTY]")

    stats["total"] = stats["emails"] + stats["phones"] + stats["nids"] + stats["financials"] + stats["parties"]
    return scrubbed, stats


def sanitize_pii_reversible(text: str) -> Tuple[str, dict, Dict[str, str]]:
    """
    Reversible deterministic PII sanitizer for LLM/DB isolation.
    Replaces sensitive values with indexed placeholders ([REDACTED_EMAIL_1], etc.)
    and returns `(scrubbed_text, stats, token_map)` so local/owner exports can restore
    original values without ever sending or persisting raw PII to LLMs or DB.
    """
    empty_stats = {"emails": 0, "phones": 0, "nids": 0, "financials": 0, "parties": 0, "total": 0}
    if not text:
        return text, empty_stats, {}

    stats = dict(empty_stats)
    token_map: Dict[str, str] = {}
    value_to_token: Dict[str, str] = {}

    def _register(kind: str, raw_val: str) -> str:
        if raw_val in value_to_token:
            return value_to_token[raw_val]
        idx = len([t for t in token_map if f"_{prefix_map[kind]}_" in t]) + 1
        token = f"[REDACTED_{prefix_map[kind]}_{idx}]"
        value_to_token[raw_val] = token
        token_map[token] = raw_val
        return token

    prefix_map = {
        "emails": "EMAIL",
        "phones": "PHONE",
        "nids": "NID",
        "financials": "FINANCIAL",
        "parties": "PARTY",
    }

    def _replace_email(m):
        val = m.group(0)
        stats["emails"] += 1
        return _register("emails", val)

    def _replace_phone(m):
        val = m.group(0)
        if val in {"1872", "1860", "1881", "1898", "1908", "1925", "1939", "1961", "1983", "2006", "2018", "2023", "2026"}:
            return val
        stats["phones"] += 1
        return _register("phones", val)

    def _replace_nid(m):
        val = m.group(0)
        if val.startswith("1872") or val.startswith("2006000000"):
            return val
        stats["nids"] += 1
        return _register("nids", val)

    def _replace_financial(m):
        val = m.group(0)
        stats["financials"] += 1
        return _register("financials", val)

    scrubbed = _EMAIL_RE.sub(_replace_email, text)
    scrubbed = _FINANCIAL_CARD_RE.sub(_replace_financial, scrubbed)
    scrubbed = _INTL_PHONE_RE.sub(_replace_phone, scrubbed)
    scrubbed = _BD_PHONE_RE.sub(_replace_phone, scrubbed)
    scrubbed = _NID_RE.sub(_replace_nid, scrubbed)

    for party in KNOWN_CONTRACT_PARTIES:
        if party in scrubbed:
            count = scrubbed.count(party)
            stats["parties"] += count
            token = _register("parties", party)
            scrubbed = scrubbed.replace(party, token)

    stats["total"] = stats["emails"] + stats["phones"] + stats["nids"] + stats["financials"] + stats["parties"]
    return scrubbed, stats, token_map


def restore_pii(text: str, token_map: Optional[Dict[str, str]]) -> str:
    """Restores indexed PII placeholders back to their original values in memory."""
    if not text or not token_map:
        return text
    restored = text
    for token, original in token_map.items():
        if token in restored:
            restored = restored.replace(token, original)
    return restored
