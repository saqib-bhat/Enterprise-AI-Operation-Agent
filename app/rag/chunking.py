from __future__ import annotations
import re
from typing import List


def chunk_text(text: str, chunk_size: int = 800, overlap: int = 200) -> List[str]:
    if not text:
        return []
    tokens = list(re.finditer(r"\S+", text))
    chunks = []
    i = 0
    while i < len(tokens):
        chunk_tokens = tokens[i : i + chunk_size]
        start = chunk_tokens[0].start()
        end = chunk_tokens[-1].end()
        chunks.append(text[start:end])
        if i + chunk_size >= len(tokens):
            break
        i += max(1, chunk_size - overlap)
    return chunks
