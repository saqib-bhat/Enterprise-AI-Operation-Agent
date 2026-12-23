"""Turn text into vectors with the all-MiniLM-L6-v2 model, run by ONNX Runtime."""
from __future__ import annotations

from functools import lru_cache
from threading import Lock
from typing import List

import numpy as np

MODEL = "sentence-transformers/all-MiniLM-L6-v2"
# A fixed version, so that questions and the stored index always use the same model.
REVISION = "c9745ed1d9f207416be6d2e6f8de32d1f16199bf"
MAX_TOKENS = 256
_BATCH = 16
_loading = Lock()


@lru_cache(maxsize=1)
def _load():
    import onnxruntime
    from huggingface_hub import hf_hub_download
    from tokenizers import Tokenizer

    tokenizer = Tokenizer.from_file(hf_hub_download(MODEL, "tokenizer.json", revision=REVISION))
    tokenizer.enable_truncation(MAX_TOKENS)
    tokenizer.enable_padding()
    options = onnxruntime.SessionOptions()
    # The arena keeps the memory of the largest batch for ever. A small server needs it back.
    options.enable_cpu_mem_arena = False
    options.intra_op_num_threads = 1
    session = onnxruntime.InferenceSession(
        hf_hub_download(MODEL, "onnx/model.onnx", revision=REVISION), options, providers=["CPUExecutionProvider"])
    return tokenizer, session


def get_model():
    """Return the tokenizer and the model. The first call downloads them, about 90 MB."""
    # Without the lock, questions that arrive together would each load their own copy.
    with _loading:
        return _load()


def embed_texts(texts: List[str]) -> np.ndarray:
    """Return one vector of length 1 per text."""
    tokenizer, session = get_model()
    batches = []
    for start in range(0, len(texts), _BATCH):
        encoded = tokenizer.encode_batch(texts[start:start + _BATCH])
        mask = np.array([item.attention_mask for item in encoded], dtype=np.int64)
        (tokens,) = session.run(["last_hidden_state"], {
            "input_ids": np.array([item.ids for item in encoded], dtype=np.int64),
            "attention_mask": mask,
            "token_type_ids": np.array([item.type_ids for item in encoded], dtype=np.int64)})
        # The model was trained with the mean of its token vectors, without the padding.
        summed = (tokens * mask[..., None]).sum(axis=1)
        batches.append(summed / np.linalg.norm(summed, axis=1, keepdims=True))
    return np.concatenate(batches).astype(np.float32) if batches else np.empty((0, 384), np.float32)
