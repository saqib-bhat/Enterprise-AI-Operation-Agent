"""Build the search index from the PDFs in data/documents."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.rag.embeddings import embed_texts  # noqa: E402
from app.rag.ingestion import ingest_documents  # noqa: E402
from app.rag.passages import split_sections  # noqa: E402
from app.rag.retrieval import sentence_texts  # noqa: E402
from app.rag.vector_store import build_index, save_index  # noqa: E402


def ingest_all(folder: Path = Path("data/documents")) -> int:
    sections = split_sections(ingest_documents(folder))
    if not sections:
        print(f"No readable PDF text found in {folder}")
        return 1
    for number, section in enumerate(sections):
        section["chunk_id"] = f"{section['source']}#{number}"
    titles = [str(section["source"]).removesuffix(".pdf").replace("_", " ") for section in sections]
    texts = [f"{title}: {section['section']}\n{section['text']}" for title, section in zip(titles, sections)]
    save_index(build_index(embed_texts(texts)), sections, embed_texts(sentence_texts(sections)))
    print(f"Indexed {len(sections)} sections from {len(set(titles))} documents")
    return 0


if __name__ == "__main__":
    raise SystemExit(ingest_all())
