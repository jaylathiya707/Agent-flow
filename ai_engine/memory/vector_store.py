"""Vector similarity math, lexical relevance scoring, and pgvector inspection."""

import math
import re

from sqlalchemy import text
from sqlalchemy.orm import Session

from ai_engine.memory.schemas import VectorBackendCapability

_WORD_RE = re.compile(r"[A-Za-z0-9_]{2,}")
_STOPWORDS: frozenset[str] = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "that",
        "this",
        "from",
        "into",
        "your",
        "our",
        "are",
        "was",
        "were",
        "have",
        "has",
        "will",
        "can",
        "not",
        "but",
        "use",
        "using",
        "build",
    }
)


def tokenize_terms(value: str) -> list[str]:
    """Extract lowercase meaningful alphanumeric tokens for lexical fallback/hybrid scoring."""
    tokens = [tok.lower() for tok in _WORD_RE.findall(value or "")]
    filtered = [t for t in tokens if t not in _STOPWORDS]
    return filtered or tokens


def cosine_similarity(vec_a: list[float] | None, vec_b: list[float] | None) -> float:
    """Compute normalized cosine similarity clamped to [0.0, 1.0]."""
    if not vec_a or not vec_b or len(vec_a) != len(vec_b):
        return 0.0
    dot = 0.0
    norm_a = 0.0
    norm_b = 0.0
    for a, b in zip(vec_a, vec_b):
        dot += a * b
        norm_a += a * a
        norm_b += b * b
    denom = math.sqrt(norm_a) * math.sqrt(norm_b)
    if denom <= 0.0:
        return 0.0
    raw = dot / denom
    # Map cosine [-1, 1] -> [0, 1] only above 0 to suppress unrelated anti-correlated vectors
    return round(max(0.0, min(1.0, raw)), 4)


def lexical_relevance_score(query: str, text_content: str) -> float:
    """Compute normalized term-overlap + phrase match relevance in [0.0, 1.0]."""
    q_terms = tokenize_terms(query)
    if not q_terms or not text_content:
        return 0.0

    lowered_text = text_content.lower()
    doc_terms = tokenize_terms(lowered_text)
    if not doc_terms:
        return 0.0

    unique_q = list(dict.fromkeys(q_terms))
    doc_term_set = set(doc_terms)
    matched = sum(1 for qt in unique_q if qt in doc_term_set)
    coverage = matched / len(unique_q)

    # Slight TF bonus when matched terms appear repeatedly, plus exact phrase boost
    if matched == 0:
        return 0.0
    freq_bonus = min(
        0.15,
        sum(min(doc_terms.count(qt), 3) for qt in unique_q if qt in doc_term_set)
        / (len(unique_q) * 20.0),
    )
    phrase_bonus = 0.15 if " ".join(unique_q[:4]) in lowered_text else 0.0
    score = min(1.0, coverage * 0.75 + freq_bonus + phrase_bonus)
    return round(score, 4)


def inspect_pgvector_capability(db: Session) -> VectorBackendCapability:
    """Inspect whether PostgreSQL pgvector extension is installed/available in read-only mode."""
    bind = db.get_bind()
    dialect = bind.dialect.name if bind is not None else "unknown"
    if dialect != "postgresql":
        return VectorBackendCapability(
            dialect=dialect,
            pgvector_available=False,
            pgvector_installed=False,
            storage_mode="json_cosine",
            notice=(
                f"Active database dialect is '{dialect}'; using portable JSON float-vector storage "
                "with exact Python cosine similarity and lexical hybrid scoring."
            ),
        )

    try:
        installed_row = db.execute(
            text("SELECT extversion FROM pg_extension WHERE extname = 'vector'")
        ).first()
        avail_row = db.execute(
            text("SELECT default_version FROM pg_available_extensions WHERE name = 'vector'")
        ).first()
        installed = installed_row is not None
        available = avail_row is not None
        notice: str | None = None
        if installed:
            storage_mode = "pgvector"
        else:
            storage_mode = "json_cosine"
            notice = (
                "PostgreSQL is running without the pgvector extension installed; "
                "using PostgreSQL JSON float arrays with application-layer cosine similarity."
            )
        return VectorBackendCapability(
            dialect="postgresql",
            pgvector_available=available,
            pgvector_installed=installed,
            storage_mode="pgvector" if storage_mode == "pgvector" else "json_cosine",
            notice=notice,
        )
    except Exception as exc:
        return VectorBackendCapability(
            dialect=dialect,
            pgvector_available=False,
            pgvector_installed=False,
            storage_mode="json_cosine",
            notice=f"Could not inspect pgvector extension ({exc}); using json_cosine fallback.",
        )


__all__ = [
    "cosine_similarity",
    "inspect_pgvector_capability",
    "lexical_relevance_score",
    "tokenize_terms",
]
