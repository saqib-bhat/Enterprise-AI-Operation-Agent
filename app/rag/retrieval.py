from __future__ import annotations

import math
import re
from collections import Counter
from functools import lru_cache
from typing import Any, Dict

import numpy as np

from .embeddings import embed_texts
from .passages import split_sentences
from .vector_store import load_index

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


@lru_cache(maxsize=2048)
def _sentence_vectors(section: str, text: str) -> tuple[tuple[str, ...], np.ndarray]:
    """Embed each sentence with its heading, because a step alone often omits its subject."""
    sentences = tuple(split_sentences(text))
    return sentences, np.asarray(embed_texts([f"{section}: {sentence}" for sentence in sentences]))


def _word_weights(metadata: list[Dict[str, Any]]) -> Dict[str, float]:
    """Weigh each word by how few sections use it, so "forklift" counts more than "vendor"."""
    counts = Counter(stem for item in metadata for stem in content_stems(f"{item.get('section')} {item.get('text')}"))
    return {stem: math.log((len(metadata) + 1) / (count + 0.5)) for stem, count in counts.items()}


def retrieve(query: str, top_k: int = 5) -> Dict[str, Any]:
    """Return the document sections that best match a question, best first, with a score for each sentence.

    The index narrows the search to a few sections by meaning. Their sentences are
    then scored by meaning (cosine similarity) plus the share of the question's
    words they contain, so a score can be at most 1 + _WORD_WEIGHT.
    """
    if not query or not query.strip():
        return {"success": False, "error": "Empty query"}

    index, metadata = load_index()
    if index is None:
        return {"success": False, "error": "No index available"}
    if not metadata:
        return {"success": True, "results": []}

    weights = _word_weights(metadata)
    unseen = math.log((len(metadata) + 1) / 0.5)
    asked = {stem: weights.get(stem, unseen) for stem in content_stems(query)}
    total = sum(asked.values())

    def shared(text: str) -> float:
        return sum(asked[stem] for stem in asked.keys() & content_stems(text)) / total if total else 0.0

    try:
        vector = np.asarray(embed_texts([query])).astype("float32")
        _, positions = index.search(vector, max(_CANDIDATES, top_k))
        results = []
        for position in positions[0]:
            if not 0 <= position < len(metadata):
                continue
            section = metadata[position]
            heading = section.get("section") or ""
            sentences, vectors = _sentence_vectors(heading, section.get("text") or "")
            if not sentences:
                continue
            scored: list[Dict[str, Any]] = [
                {"text": text, "score": round(float(similarity) + _WORD_WEIGHT * shared(f"{heading} {text}"), 4)}
                for text, similarity in zip(sentences, vectors @ vector[0])]
            results.append({
                **{key: section.get(key) for key in ("chunk_id", "source", "page", "section", "text")},
                "score": max(item["score"] for item in scored),
                "sentences": scored,
            })
    except Exception:
        return {"success": False, "error": "RAG embedding model unavailable"}
    results.sort(key=lambda item: -item["score"])
    return {"success": True, "results": results[:top_k]}
