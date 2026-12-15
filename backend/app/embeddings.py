"""Local ONNX encoders for BGE-M3 embeddings and BGE rerankers."""

import logging
from pathlib import Path
from threading import Lock
from time import monotonic

import numpy as np
import onnxruntime as ort
from flask import current_app
from tokenizers import Tokenizer

LOGGER = logging.getLogger(__name__)
MODEL_FILE = "model_quantized.onnx"
TOKENIZER_FILE = "tokenizer.json"
EMBEDDING_DIM = 1024
MAX_LENGTH = 512
FAILURE_COOLDOWN = 60.0

_cache = {}
_cache_lock = Lock()
_failures = {}


def _enabled():
    try:
        return bool(current_app.config.get("RAG_ENABLED", True))
    except RuntimeError:
        return False


def _directory(key):
    return Path(current_app.config[key])


def _available(directory):
    return (directory / MODEL_FILE).is_file() and (directory / TOKENIZER_FILE).is_file()


class Encoder:
    def __init__(self, directory, kind):
        self.kind = kind
        self.session = ort.InferenceSession(str(directory / MODEL_FILE), providers=["CPUExecutionProvider"])
        self.tokenizer = Tokenizer.from_file(str(directory / TOKENIZER_FILE))
        self.tokenizer.enable_truncation(max_length=MAX_LENGTH)
        pad = self.tokenizer.token_to_id("<pad>")
        if pad is not None:
            self.tokenizer.enable_padding(pad_id=pad, pad_token="<pad>")
        self.input_names = {item.name for item in self.session.get_inputs()}
        self.lock = Lock()

    def _run(self, encodings):
        inputs = {
            "input_ids": np.asarray([item.ids for item in encodings], dtype=np.int64),
            "attention_mask": np.asarray([item.attention_mask for item in encodings], dtype=np.int64),
        }
        if "token_type_ids" in self.input_names:
            inputs["token_type_ids"] = np.zeros_like(inputs["input_ids"])
        with self.lock:
            return self.session.run(None, {key: value for key, value in inputs.items() if key in self.input_names})

    def embed(self, texts):
        encodings = self.tokenizer.encode_batch([text or " " for text in texts])
        outputs = self._run(encodings)
        values = outputs[0]
        vectors = values[:, 0] if values.ndim == 3 else values
        norms = np.linalg.norm(vectors, axis=1, keepdims=True)
        return (vectors / np.clip(norms, 1e-12, None)).astype(np.float32).tolist()

    def scores(self, query, documents):
        encodings = self.tokenizer.encode_batch([(query, document or " ") for document in documents])
        outputs = self._run(encodings)
        values = np.asarray(outputs[0], dtype=np.float32)
        if values.ndim == 2 and values.shape[1] > 1:
            logits = values[:, 1] - values[:, 0]
        else:
            logits = values.reshape(-1)
        return (1.0 / (1.0 + np.exp(-logits))).astype(np.float32).tolist()


def _encoder(key, kind):
    if not _enabled():
        return None
    directory = _directory(key)
    if not _available(directory):
        return None
    cache_key = (str(directory), kind)
    if _failures.get(cache_key, 0) > monotonic():
        return None
    with _cache_lock:
        if cache_key not in _cache:
            try:
                _cache[cache_key] = Encoder(directory, kind)
            except Exception as error:  # noqa: BLE001 - model files are optional
                LOGGER.warning("RAG %s model unavailable (%s)", kind, type(error).__name__)
                _failures[cache_key] = monotonic() + FAILURE_COOLDOWN
                return None
        return _cache[cache_key]


def embed_texts(texts):
    encoder = _encoder("RAG_EMBEDDING_MODEL_DIR", "embedding")
    if encoder is None:
        return None
    vectors = []
    try:
        for start in range(0, len(texts), 8):
            vectors.extend(encoder.embed(texts[start:start + 8]))
    except Exception as error:  # noqa: BLE001
        LOGGER.warning("RAG embedding failed (%s)", type(error).__name__)
        return None
    return vectors


def embed_query(text):
    vectors = embed_texts([text])
    return vectors[0] if vectors else None


def rerank(query, documents):
    encoder = _encoder("RAG_RERANKER_MODEL_DIR", "reranker")
    if encoder is None or not documents:
        return None
    scores = []
    try:
        for start in range(0, len(documents), 8):
            scores.extend(encoder.scores(query, documents[start:start + 8]))
    except Exception as error:  # noqa: BLE001
        LOGGER.warning("RAG rerank failed (%s)", type(error).__name__)
        return None
    return scores


def status():
    embedding = _directory("RAG_EMBEDDING_MODEL_DIR")
    reranker = _directory("RAG_RERANKER_MODEL_DIR")
    return {
        "enabled": _enabled(),
        "embedding_model": "BGE-M3",
        "embedding_available": _enabled() and _available(embedding),
        "embedding_dir": str(embedding),
        "reranker_model": "BGE-Reranker-v2-M3",
        "reranker_available": _enabled() and _available(reranker),
        "reranker_dir": str(reranker),
        "dimension": EMBEDDING_DIM,
    }
