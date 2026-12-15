"""Split policy documents into sections and complete sentences.

A section is the unit that is searched, and a sentence is the unit that is
quoted. Answers repeat source sentences word for word, so table rows, headings
and broken fragments must never be returned as sentences.
"""
from __future__ import annotations

import re
from typing import Dict, List

from app.rag.chunking import chunk_text
from app.rag.ingestion import join_wrapped_pdf_lines

_HEADING = re.compile(r"^\d{1,2}\.\s+[A-Z][^.!?:;]{2,70}$")
_BANNER = re.compile(r"^(?:Rewritten operating document|Sample policy document)\b.*$", re.IGNORECASE)
# Words glued together by PDF extraction, such as "consistentwiththesource".
_GLUED = re.compile(
    r"\b(?=[A-Za-z]{20,}\b)[A-Za-z]*(?:and|with|the|for|before|after|from|source|policy)[A-Za-z]*\b"
    r"|[a-z][.,](?=[A-Za-z])|\b[A-Za-z]{4,}\d{3,}", re.IGNORECASE)


def split_sentences(text: str) -> List[str]:
    """Return the complete sentences of a section, without step numbers."""
    sentences: List[str] = []
    for line in join_wrapped_pdf_lines(text.replace("\r\n", "\n")).splitlines():
        line = re.sub(r"\s+", " ", line).strip()
        if _BANNER.match(line):
            continue
        line = re.sub(r"^(?:\d{1,2}\.|[-•*])\s+", "", line)
        for sentence in re.split(r"(?<=[.!?])\s+(?=[A-Z])", line):
            complete = sentence.endswith((".", "!", "?")) and len(sentence.split()) >= 4
            if complete and not _GLUED.search(sentence) and sentence not in sentences:
                sentences.append(sentence)
    return sentences


def split_sections(pages: List[Dict], max_words: int = 200) -> List[Dict]:
    """Split page texts at numbered headings. A section that runs on keeps its heading on the next page."""
    sections: List[Dict] = []
    source, heading = None, ""
    for page in pages:
        if page.get("source") != source:
            source, heading = page.get("source"), ""
        body: List[str] = []

        def close() -> None:
            text = "\n".join(body).strip()
            if split_sentences(text):
                for part in chunk_text(text, chunk_size=max_words, overlap=0):
                    sections.append({"source": source, "page": page.get("page"), "section": heading, "text": part})
            body.clear()

        for line in join_wrapped_pdf_lines(page.get("text") or "").splitlines():
            line = line.strip()
            if _BANNER.match(line):
                continue
            if _HEADING.match(line) and len(line.split()) <= 9:
                close()
                heading = re.sub(r"^\d{1,2}\.\s+", "", line)
            else:
                body.append(line)
        close()
    return sections
