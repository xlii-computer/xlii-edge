"""Recursive-v1 text chunking for vector backends (open-home P1c)."""

from __future__ import annotations

import re
from dataclasses import dataclass

CHUNKER_ALGORITHM = "recursive-v1"
DEFAULT_MAX_CHUNK_CHARS = 2000
DEFAULT_OVERLAP_CHARS = 200

_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")
_PARAGRAPH_SPLIT = re.compile(r"\n\n+")


@dataclass(frozen=True)
class TextChunk:
    index: int
    text: str


def is_binary(data: bytes) -> bool:
    """Null bytes mean not text — skip embedding (Pinecone-only path)."""
    return b"\x00" in data


def chunk_text(
    text: str,
    *,
    max_chunk_chars: int = DEFAULT_MAX_CHUNK_CHARS,
    overlap_chars: int = DEFAULT_OVERLAP_CHARS,
) -> list[TextChunk]:
    """Split *text* into deterministic, unicode-safe chunks."""
    pieces = _split_recursive(text, max_chunk_chars, overlap_chars)
    if not pieces:
        pieces = [""]
    return [TextChunk(index=i, text=piece) for i, piece in enumerate(pieces)]


def chunk_bytes(
    data: bytes,
    *,
    max_chunk_chars: int = DEFAULT_MAX_CHUNK_CHARS,
    overlap_chars: int = DEFAULT_OVERLAP_CHARS,
    max_file_bytes: int | None = None,
) -> list[TextChunk] | None:
    """Decode and chunk, or return None when oversize / binary."""
    if max_file_bytes is not None and len(data) > max_file_bytes:
        return None
    if is_binary(data):
        return None
    return chunk_text(
        data.decode("utf-8", errors="replace"),
        max_chunk_chars=max_chunk_chars,
        overlap_chars=overlap_chars,
    )


def _split_recursive(text: str, max_chunk_chars: int, overlap_chars: int) -> list[str]:
    stripped = text.strip()
    if not stripped:
        return []
    out: list[str] = []
    for para in _PARAGRAPH_SPLIT.split(stripped):
        para = para.strip()
        if not para:
            continue
        out.extend(_split_paragraph(para, max_chunk_chars, overlap_chars))
    return out


def _split_paragraph(para: str, max_chunk_chars: int, overlap_chars: int) -> list[str]:
    if len(para) <= max_chunk_chars:
        return [para]
    out: list[str] = []
    for sentence in _SENTENCE_SPLIT.split(para):
        sentence = sentence.strip()
        if not sentence:
            continue
        if len(sentence) <= max_chunk_chars:
            out.append(sentence)
        else:
            out.extend(_window_chunks(sentence, max_chunk_chars, overlap_chars))
    return out


def _window_chunks(text: str, max_len: int, overlap: int) -> list[str]:
    if len(text) <= max_len:
        return [text]
    overlap = min(overlap, max_len - 1)
    out: list[str] = []
    start = 0
    while start < len(text):
        end = min(start + max_len, len(text))
        out.append(text[start:end])
        if end >= len(text):
            break
        start = max(start + 1, end - overlap)
    return out
