"""Safe document ingestion and text extraction for TXT, Markdown, and PDF files."""

import hashlib
from io import BytesIO
from pathlib import Path, PurePosixPath
import re

from pypdf import PdfReader

from ai_engine.memory.schemas import (
    DocumentExtractionResult,
    DocumentFormatLiteral,
    ExtractedPage,
    detect_sensitive_secret,
)

SUPPORTED_EXTENSIONS: dict[str, DocumentFormatLiteral] = {
    ".txt": "txt",
    ".md": "md",
    ".markdown": "md",
    ".pdf": "pdf",
}

DEFAULT_MAX_DOCUMENT_BYTES = 10 * 1024 * 1024  # 10 MiB lightweight limit


class DocumentIngestionError(ValueError):
    """Raised when an uploaded document fails format, size, or extraction validation."""


def sanitize_filename(file_name: str) -> str:
    """Strip path traversal components and control chars from an uploaded filename."""
    cleaned = file_name.replace("\\", "/").strip()
    base = PurePosixPath(cleaned).name
    safe = re.sub(r"[^A-Za-z0-9._ -]+", "_", base).strip(" .")
    return safe or "document.txt"


def detect_document_format(file_name: str) -> DocumentFormatLiteral:
    """Validate and map supported filename extensions."""
    suffix = Path(sanitize_filename(file_name)).suffix.lower()
    fmt = SUPPORTED_EXTENSIONS.get(suffix)
    if fmt is None:
        supported = ", ".join(sorted(SUPPORTED_EXTENSIONS))
        raise DocumentIngestionError(
            f"Unsupported document extension '{suffix or '(none)'}'. Supported: {supported}."
        )
    return fmt


def _decode_text_bytes(raw_bytes: bytes) -> str:
    """Decode UTF-8 (with BOM support) cleanly, falling back to UTF-16 or Latin-1."""
    if b"\x00" in raw_bytes[:1024]:
        # Reject binary executables disguised as .txt/.md unless clearly UTF-16 BOM
        if not (raw_bytes.startswith(b"\xff\xfe") or raw_bytes.startswith(b"\xfe\xff")):
            raise DocumentIngestionError(
                "File appears to contain binary data and could not be read as text."
            )
    for encoding in ("utf-8-sig", "utf-8", "utf-16", "cp1252", "latin-1"):
        try:
            return raw_bytes.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise DocumentIngestionError("Could not decode text document with supported character encodings.")


def _extract_markdown_sections(text: str) -> list[ExtractedPage]:
    """Split Markdown document by top/sub headings into logical sections."""
    lines = text.splitlines()
    sections: list[ExtractedPage] = []
    current_heading: str | None = None
    buffer: list[str] = []

    def _flush() -> None:
        joined = "\n".join(buffer).strip()
        if joined:
            sections.append(
                ExtractedPage(
                    page_number=None,
                    section_title=current_heading[:255] if current_heading else None,
                    text=joined,
                )
            )

    for line in lines:
        heading_match = re.match(r"^\s{0,3}(#{1,6})\s+(.+?)\s*$", line)
        if heading_match:
            _flush()
            buffer = [line]
            current_heading = heading_match.group(2).strip("# ").strip()
        else:
            buffer.append(line)

    _flush()
    if not sections and text.strip():
        sections.append(ExtractedPage(page_number=None, section_title=None, text=text.strip()))
    return sections


def _extract_pdf_pages(raw_bytes: bytes) -> tuple[list[ExtractedPage], list[str]]:
    """Extract per-page text from PDF bytes using lightweight pypdf."""
    warnings: list[str] = []
    try:
        reader = PdfReader(BytesIO(raw_bytes))
    except Exception as exc:
        raise DocumentIngestionError(f"Invalid or corrupted PDF file: {exc}") from exc

    if getattr(reader, "is_encrypted", False):
        raise DocumentIngestionError("Encrypted/password-protected PDF files are not supported.")

    pages: list[ExtractedPage] = []
    for idx, page in enumerate(reader.pages, start=1):
        try:
            page_text = (page.extract_text() or "").strip()
        except Exception as exc:
            warnings.append(f"Failed to extract text from PDF page {idx}: {exc}")
            continue
        if page_text:
            pages.append(
                ExtractedPage(
                    page_number=idx,
                    section_title=f"Page {idx}",
                    text=page_text,
                )
            )

    if not pages:
        raise DocumentIngestionError(
            "No extractable text found in PDF (it may contain only scanned images without OCR)."
        )
    if len(pages) < len(reader.pages):
        skipped = len(reader.pages) - len(pages)
        warnings.append(f"{skipped} PDF page(s) contained no extractable text and were skipped.")

    return pages, warnings


def extract_document_content(
    *,
    file_name: str,
    raw_bytes: bytes,
    title: str | None = None,
    max_bytes: int = DEFAULT_MAX_DOCUMENT_BYTES,
    reject_secrets: bool = True,
) -> DocumentExtractionResult:
    """Validate uploaded bytes and extract normalized text + page/section structure."""
    if not raw_bytes:
        raise DocumentIngestionError("Uploaded document is empty (0 bytes).")
    if len(raw_bytes) > max_bytes:
        raise DocumentIngestionError(
            f"Document exceeds maximum allowed size of {max_bytes // (1024 * 1024)} MiB."
        )

    safe_name = sanitize_filename(file_name)
    fmt = detect_document_format(safe_name)
    sha256_hex = hashlib.sha256(raw_bytes).hexdigest()
    warnings: list[str] = []

    if fmt == "pdf":
        pages, pdf_warnings = _extract_pdf_pages(raw_bytes)
        warnings.extend(pdf_warnings)
        raw_text = "\n\n".join(p.text for p in pages)
        page_count = max(len(pages), 1)
    elif fmt == "md":
        decoded = _decode_text_bytes(raw_bytes).replace("\r\n", "\n").strip()
        if not decoded:
            raise DocumentIngestionError("Markdown document contains no readable text.")
        pages = _extract_markdown_sections(decoded)
        raw_text = decoded
        page_count = 1
    else:  # txt
        decoded = _decode_text_bytes(raw_bytes).replace("\r\n", "\n").strip()
        if not decoded:
            raise DocumentIngestionError("Text document contains no readable text.")
        pages = [ExtractedPage(page_number=1, section_title=None, text=decoded)]
        raw_text = decoded
        page_count = 1

    if reject_secrets:
        secret_kind = detect_sensitive_secret(raw_text)
        if secret_kind is not None:
            raise DocumentIngestionError(
                f"Rejected document because it appears to contain sensitive credential material ({secret_kind})."
            )

    clean_title = (title or Path(safe_name).stem or "Untitled Document").strip()[:255]
    return DocumentExtractionResult(
        title=clean_title,
        file_name=safe_name,
        file_format=fmt,
        size_bytes=len(raw_bytes),
        sha256_hex=sha256_hex,
        page_count=page_count,
        raw_text=raw_text,
        pages=pages,
        warnings=warnings,
    )


__all__ = [
    "DEFAULT_MAX_DOCUMENT_BYTES",
    "DocumentIngestionError",
    "SUPPORTED_EXTENSIONS",
    "detect_document_format",
    "extract_document_content",
    "sanitize_filename",
]
