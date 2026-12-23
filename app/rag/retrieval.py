from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Dict

import numpy as np

from app.monitoring import current

from .embeddings import embed_texts
from .passages import split_sentences
from .vector_store import METADATA_PATH, index_exists, load_index, load_sentences

# Sections taken from the index before their sentences are compared with the question.
_CANDIDATES = 20
# How much shared words add to the cosine similarity of a sentence, at most.
_WORD_WEIGHT = 0.2


_QUESTION_WORDS = frozenset("""
about after also and another any are can before could does for from give handle handled happen happens has have how into long
many much must need needed often our out please should show soon tell that the their them there these they this
those through use used what when where which who whom whose why will with would you your explain describe define
list summarize summarise policy policies rule rules procedure procedures process company there
""".split())


def content_stems(text: str) -> set[str]:
    """Return the first letters of each meaningful word, so "reordered" matches "reorder"."""
    return {word[:5] for word in re.findall(r"[a-z]{3,}", text.lower()) if word not in _QUESTION_WORDS}


def _sentences(section: Dict[str, Any]) -> list[str]:
    return split_sentences(section.get("text") or "")


def sentence_texts(sections: list[Dict[str, Any]]) -> list[str]:
    """Return every sentence with its heading, because a step alone often omits its subject."""
    return [f"{section.get('section') or ''}: {text}" for section in sections for text in _sentences(section)]


def _word_weights(metadata: list[Dict[str, Any]]) -> Dict[str, float]:
    """Weigh each word by how few sections use it, so "forklift" counts more than "vendor"."""
    counts = Counter(stem for item in metadata for stem in content_stems(f"{item.get('section')} {item.get('text')}"))
    return {stem: math.log((len(metadata) + 1) / (count + 0.5)) for stem, count in counts.items()}


@dataclass(frozen=True)
class Library:
    """The search index and what is worked out from it once."""
    index: Any
    sections: list[Dict[str, Any]]
    sentences: list[list[str]]
    vectors: list[np.ndarray]
    weights: Dict[str, float]


@lru_cache(maxsize=1)
def _read_library(changed: float) -> Library:
    index, sections = load_index()
    sentences = [_sentences(section) for section in sections]
    count = sum(map(len, sentences))
    vectors = load_sentences()
    if vectors is None or len(vectors) != count:
        # An index from before sentence vectors were stored.
        vectors = embed_texts(sentence_texts(sections))
    ends = np.cumsum([len(items) for items in sentences])[:-1]
    return Library(index, sections, sentences, np.split(vectors, ends), _word_weights(sections))


def library() -> Library | None:
    """Return the index, and read it again after scripts/ingest_documents.py has changed it."""
    return _read_library(METADATA_PATH.stat().st_mtime) if index_exists() else None


def retrieve(query: str, top_k: int = 5) -> Dict[str, Any]:
    """Return the document sections that best match a question, best first, with a score for each sentence.

    The index narrows the search to a few sections by meaning. Their sentences are
    then scored by meaning (cosine similarity) plus the share of the question's
    words they contain, so a score can be at most 1 + _WORD_WEIGHT.
    """
    if not query or not query.strip():
        return {"success": False, "error": "Empty query"}

    try:
        books = library()
        if books is None:
            return {"success": False, "error": "No index available"}
        if not books.sections:
            return {"success": True, "results": []}
        vector = embed_texts([query])
    except Exception as error:
        current().record_error(error, "rag")
        return {"success": False, "error": "RAG embedding model unavailable"}

    unseen = math.log((len(books.sections) + 1) / 0.5)
    asked = {stem: books.weights.get(stem, unseen) for stem in content_stems(query)}
    total = sum(asked.values())

    def shared(text: str) -> float:
        return sum(asked[stem] for stem in asked.keys() & content_stems(text)) / total if total else 0.0

    _, positions = books.index.search(vector, max(_CANDIDATES, top_k))
    results = []
    for position in positions[0]:
        if not 0 <= position < len(books.sections) or not books.sentences[position]:
            continue
        section = books.sections[position]
        heading = section.get("section") or ""
        scored: list[Dict[str, Any]] = [
            {"text": text, "score": round(float(similarity) + _WORD_WEIGHT * shared(f"{heading} {text}"), 4)}
            for text, similarity in zip(books.sentences[position], books.vectors[position] @ vector[0])]
        results.append({
            **{key: section.get(key) for key in ("chunk_id", "source", "page", "section", "text")},
            "score": max(item["score"] for item in scored),
            "sentences": scored,
        })
    results.sort(key=lambda item: -item["score"])
    return {"success": True, "results": results[:top_k]}
