import hashlib
import re
from functools import lru_cache

import httpx
import numpy as np

from app.core.config import settings

_SYN = {"rental": "rent", "lease": "rent", "leased": "rent", "rented": "rent", "landlord": "owner", "proprietor": "owner",
        "owned": "owner", "owns": "owner", "ownership": "owner", "size": "area", "sqft": "area", "footage": "area", "sq": "area",
        "empty": "vacant", "unoccupied": "vacant", "available": "vacant", "tenant": "occupied", "occupancy": "occupied",
        "inr": "rupee", "rs": "rupee", "payment": "rent", "monthly": "month", "paid": "rent", "contract": "lease"}
_TOK = re.compile(r"[a-z0-9]+")


def _h(s: str):
    d = hashlib.blake2b(s.encode(), digest_size=8).digest()
    n = int.from_bytes(d, "big")
    return n >> 1, 1.0 if n & 1 else -1.0


class HashEmbedder:
    name = "hash"

    def __init__(self, dim: int):
        self.dim = dim

    def embed(self, texts: list[str]) -> np.ndarray:
        out = np.zeros((len(texts), self.dim), dtype=np.float32)
        for i, t in enumerate(texts):
            toks = [_SYN.get(w, w) for w in _TOK.findall(t.lower())]
            feats = [(w, 1.0) for w in toks] + [(f"{a}_{b}", 0.7) for a, b in zip(toks, toks[1:])]
            for w in toks:
                if len(w) >= 5:
                    feats += [("#" + w[j:j + 3], 0.25) for j in range(len(w) - 2)]
            for f, wt in feats:
                idx, sign = _h(f)
                out[i, idx % self.dim] += sign * wt
            n = np.linalg.norm(out[i])
            if n:
                out[i] /= n
        return out


class SentenceTransformerEmbedder:
    def __init__(self, model_name: str):
        from sentence_transformers import SentenceTransformer  # optional heavy dependency
        self.model = SentenceTransformer(model_name)
        self.dim = self.model.get_sentence_embedding_dimension()
        self.name = "st-" + re.sub(r"[^a-z0-9]+", "", model_name.lower())[-24:]

    def embed(self, texts):
        return np.asarray(self.model.encode(texts, normalize_embeddings=True), dtype=np.float32)


class GeminiEmbedder:
    def __init__(self):
        if not settings.gemini_api_key:
            raise RuntimeError("GEMINI_API_KEY is required for EMBEDDING_BACKEND=gemini")
        self.dim, self.name = 768, "gemini-" + settings.gemini_embedding_model.replace("/", "")

    def embed(self, texts):
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{settings.gemini_embedding_model}:batchEmbedContents"
        vecs = []
        for i in range(0, len(texts), 50):
            batch = texts[i:i + 50]
            body = {"requests": [{"model": f"models/{settings.gemini_embedding_model}", "content": {"parts": [{"text": t[:8000]}]}} for t in batch]}
            r = httpx.post(url, json=body, headers={"x-goog-api-key": settings.gemini_api_key}, timeout=settings.llm_timeout_seconds)
            r.raise_for_status()
            vecs += [e["values"] for e in r.json()["embeddings"]]
        a = np.asarray(vecs, dtype=np.float32)
        return a / np.maximum(np.linalg.norm(a, axis=1, keepdims=True), 1e-9)


@lru_cache
def get_embedder():
    b = settings.embedding_backend
    if b == "sentence-transformers":
        return SentenceTransformerEmbedder(settings.sentence_transformer_model)
    if b == "gemini":
        return GeminiEmbedder()
    return HashEmbedder(settings.embedding_dim)


"""Embedding providers. Default 'hash' is fully offline/deterministic (feature hashing + small domain synonym map).
For better semantic recall configure EMBEDDING_BACKEND=sentence-transformers (local model) or gemini."""