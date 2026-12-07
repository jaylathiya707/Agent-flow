"""Prompt grounding and citation builders connecting RAG & Memory to AgentFlow agents."""

from ai_engine.memory.schemas import RAGCitation, RAGContextPacket, RetrievedChunk, RetrievedMemory


def build_citations_from_chunks(chunks: list[RetrievedChunk]) -> list[RAGCitation]:
    """Convert retrieved chunks into deduplicated verified source citations."""
    citations: list[RAGCitation] = []
    seen_chunk_ids: set[str] = set()
    for ch in chunks:
        if ch.chunk_id in seen_chunk_ids:
            continue
        seen_chunk_ids.add(ch.chunk_id)
        citations.append(
            RAGCitation(
                document_id=ch.document_id,
                document_title=ch.document_title,
                file_name=ch.file_name,
                chunk_id=ch.chunk_id,
                chunk_index=ch.chunk_index,
                page_number=ch.page_number,
                section_title=ch.section_title,
                score=ch.score,
            )
        )
    return citations


def format_rag_context_prompt(
    packet: RAGContextPacket,
    *,
    max_chunks: int = 5,
    max_memories: int = 5,
) -> str:
    """Format retrieved chunks and long-term memories into safe prompt context with citations.

    Returns an empty string if neither chunks nor memories matched.
    """
    if not packet.chunks and not packet.memories:
        return ""

    sections: list[str] = []

    if packet.memories:
        mem_lines = ["Relevant Long-Term Agent Memories:"]
        for mem in packet.memories[:max_memories]:
            mem_lines.append(
                f"- [{mem.scope}/{mem.category}] {mem.title}: {mem.content[:320]}"
            )
        sections.append("\n".join(mem_lines))

    if packet.chunks:
        chunk_lines = [
            f"Retrieved Workspace Knowledge Base Context (mode={packet.retrieval_mode}):"
        ]
        for ch in packet.chunks[:max_chunks]:
            loc_parts = [f"chunk #{ch.chunk_index}"]
            if ch.page_number is not None:
                loc_parts.append(f"page {ch.page_number}")
            if ch.section_title:
                loc_parts.append(f"section '{ch.section_title}'")
            loc = " | ".join(loc_parts)
            chunk_lines.append(
                f"- Citation [{ch.document_title} ({ch.file_name}) | {loc} | score={ch.score:.2f}]: "
                f"{ch.snippet[:420]}"
            )
        sections.append("\n".join(chunk_lines))

    return "\n\n".join(sections)


__all__ = [
    "build_citations_from_chunks",
    "format_rag_context_prompt",
]
