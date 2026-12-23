from pathlib import Path
import os
import sys
import json
import subprocess
import faiss
import numpy as np
import pytest
from huggingface_hub import try_to_load_from_cache

from app.rag.embeddings import MODEL, REVISION, embed_texts
from app.rag.retrieval import sentence_texts


def _embedding_model_is_cached() -> bool:
    """Check cache only; never make a network request while collecting tests."""
    return all(isinstance(try_to_load_from_cache(MODEL, name, revision=REVISION), str)
               for name in ("tokenizer.json", "onnx/model.onnx"))


def _run_rag_subprocess(script: str, store: Path):
    root = Path(__file__).resolve().parents[1]
    env = os.environ.copy()
    env['PYTHONPATH'] = str(root)
    env['VECTOR_STORE_PATH'] = str(store)
    env['HF_HUB_OFFLINE'] = '1'
    result = subprocess.run(
        [sys.executable, '-c', script],
        capture_output=True,
        text=True,
        cwd=root,
        env=env,
    )
    if result.returncode != 0:
        raise AssertionError(
            f"Subprocess failed with return code {result.returncode}\n"
            f"stdout:\n{result.stdout}\n"
            f"stderr:\n{result.stderr}"
        )
    lines = [line for line in result.stdout.strip().splitlines() if line.strip()]
    if not lines:
        raise AssertionError("Subprocess returned no output")
    return json.loads(lines[-1])


def test_ingest_and_chunk(tmp_path):
    if not _embedding_model_is_cached():
        pytest.skip("The embedding model is not cached locally; network access is disabled")
    script = r'''
import json
from pathlib import Path
from scripts import ingest_documents as ingest_module
from app.rag.ingestion import ingest_documents as ingest_fn
from app.rag.passages import split_sections

ingest_module.ingest_all()
docs = ingest_fn(Path('data/documents'))
chunks = split_sections(docs)
print(json.dumps({'docs': bool(docs), 'chunks': bool(chunks)}))
'''
    result = _run_rag_subprocess(script, tmp_path)
    assert result['docs'] is True
    assert result['chunks'] is True
    assert (tmp_path / 'index.faiss').exists()


def test_embeddings_and_faiss(tmp_path):
    if not _embedding_model_is_cached():
        pytest.skip("The embedding model is not cached locally; network access is disabled")
    script = r'''
import json
from pathlib import Path
from app.rag.ingestion import ingest_documents
from app.rag.passages import split_sections
from app.rag.embeddings import get_model, embed_texts
from app.rag.vector_store import build_index, save_index, load_index

Docs = ingest_documents(Path('data/documents'))
chunks = split_sections(Docs)
texts = [c['text'] or '' for c in chunks]
model = get_model()
embs = embed_texts(texts[:10])
index = build_index(embs)
save_index(index, chunks[:10])
idx, meta = load_index()
print(json.dumps({'shape': list(embs.shape), 'idx': idx is not None, 'meta_len': len(meta)}))
'''
    result = _run_rag_subprocess(script, tmp_path)
    assert result['shape'][1] == 384
    assert result['idx'] is True
    assert isinstance(result['meta_len'], int)


def test_retrieval_and_citations(tmp_path):
    if not _embedding_model_is_cached():
        pytest.skip("The embedding model is not cached locally; network access is disabled")
    script = r'''
import json
from scripts import ingest_documents
from app.rag.retrieval import retrieve

ingest_documents.ingest_all()
res = retrieve('reorder thresholds', top_k=3)
results = res.get('results', [])
valid = all(
    all(k in r for k in ('chunk_id', 'source', 'page', 'text'))
    for r in results[:1]
)
print(json.dumps({'success': res.get('success', False), 'results': len(results), 'valid': valid}))
'''
    result = _run_rag_subprocess(script, tmp_path)
    assert result['success'] is True
    assert isinstance(result['results'], int)
    assert result['valid'] is True


def test_the_stored_index_fits_the_model_in_use():
    """The index was built earlier, perhaps on another computer. A different model would give wrong matches."""
    if not _embedding_model_is_cached():
        pytest.skip("The embedding model is not cached locally; network access is disabled")
    store = Path(__file__).resolve().parents[1] / "vector_store"
    sections = json.loads((store / "metadata.json").read_text(encoding="utf-8"))
    texts = sentence_texts(sections)
    stored = np.load(store / "sentences.npy")
    assert len(stored) == len(texts)
    assert faiss.read_index(str(store / "index.faiss")).ntotal == len(sections)
    assert np.allclose((embed_texts(texts[:40]) * stored[:40]).sum(axis=1), 1, atol=1e-3)
