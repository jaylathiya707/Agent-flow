"""Deterministic, overlap-aware document chunker preserving page & section metadata."""

from dataclasses import dataclass

from ai_engine.memory.schemas import ChunkSpec, DocumentExtractionResult


@dataclass(frozen=True)
class ChunkConfig:
    """Configurable character-window chunking settings."""

    chunk_size: int = 1000
    chunk_overlap: int = 150

    def __post_init__(self) -> None:
        if self.chunk_size < 100 or self.chunk_size > 8000:
            raise ValueError("chunk_size must be between 100 and 8000 characters.")
        if self.chunk_overlap < 0 or self.chunk_overlap >= self.chunk_size:
            raise ValueError("chunk_overlap must be >= 0 and strictly less than chunk_size.")


def estimate_token_count(text: str) -> int:
    """Approximate token count lightweightly without heavyweight tokenizer dependencies."""
    words = len(text.split())
    char_est = max(1, len(text) // 4)
    return max(words, char_est, 1)


def _find_clean_split_end(text: str, start: int, hard_end: int) -> int:
    """Prefer paragraph, sentence, or whitespace boundary near hard_end."""
    if hard_end >= len(text):
        return len(text)
    min_boundary = start + int((hard_end - start) * 0.55)
    for sep in ("\n\n", "\n", ". ", "! ", "? ", " "):
        idx = text.rfind(sep, min_boundary, hard_end)
        if idx > start:
            return idx + (0 if sep == " " else len(sep.rstrip()))
    return hard_end


def chunk_document(
    extraction: DocumentExtractionResult,
    *,
    config: ChunkConfig | None = None,
) -> list[ChunkSpec]:
    """Split extracted document pages/sections into overlapping, cited chunks."""
    cfg = config or ChunkConfig()
    chunks: list[ChunkSpec] = []
    global_offset = 0
    chunk_idx = 0

    for page in extraction.pages:
        page_text = page.text.strip()
        if not page_text:
            continue

        start = 0
        text_len = len(page_text)
        while start < text_len:
            hard_end = min(start + cfg.chunk_size, text_len)
            end = _find_clean_split_end(page_text, start, hard_end)
            if end <= start:
                end = hard_end

            slice_text = page_text[start:end].strip()
            if slice_text:
                chunks.append(
                    ChunkSpec(
                        chunk_index=chunk_idx,
                        content=slice_text,
                        token_count=estimate_token_count(slice_text),
                        char_start=global_offset + start,
                        char_end=global_offset + end,
                        page_number=page.page_number,
                        section_title=page.section_title,
                        metadata={
                            "file_name": extraction.file_name,
                            "file_format": extraction.file_format,
                            "page_number": page.page_number,
                            "section_title": page.section_title,
                        },
                    )
                )
                chunk_idx += 1

            if end >= text_len:
                break
            next_start = max(start + 1, end - cfg.chunk_overlap)
            start = next_start

        global_offset += text_len + 2

    return chunks


__all__ = [
    "ChunkConfig",
    "chunk_document",
    "estimate_token_count",
]
