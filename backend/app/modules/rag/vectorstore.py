"""Vector database abstraction: ChromaDB (default) or FAISS. One collection/index per tenant + embedder name,
so tenants never share an index and a change of embedding model can never mix dimensions."""
import hashlib
import json
import threading
from functools import lru_cache
from pathlib import Path

import numpy as np

from app.core.config import settings
from app.modules.rag.embeddings import get_embedder


def _persist_dir() -> Path:
    p = Path(settings.vector_persist_dir or Path(settings.storage_dir) / "vectors")
    p.mkdir(parents=True, exist_ok=True)
    return p


def _cname(org_id: str) -> str:
    return f"org_{org_id}_{get_embedder().name}"[:60]


class ChromaStore:
    backend = "chroma"

    def __init__(self):
        import chromadb
        from chromadb.config import Settings as CS
        if settings.chroma_host:  # server mode: safe for many workers/replicas
            self.client = chromadb.HttpClient(host=settings.chroma_host, port=settings.chroma_port, settings=CS(anonymized_telemetry=False))
        else:  # embedded mode: ONE api process only (index files are not shared safely between processes)
            self.client = chromadb.PersistentClient(path=str(_persist_dir() / "chroma"), settings=CS(anonymized_telemetry=False))

    def _col(self, org_id):
        return self.client.get_or_create_collection(_cname(org_id), metadata={"hnsw:space": "cosine"})

    def ping(self):
        self.client.heartbeat()

    @staticmethod
    def _where(where):
        if not where:
            return None
        items = [{k: v} for k, v in where.items()]
        return items[0] if len(items) == 1 else {"$and": items}

    def upsert(self, org_id, ids, vectors, metadatas):
        if ids:
            self._col(org_id).upsert(ids=ids, embeddings=np.asarray(vectors).tolist(), metadatas=metadatas)

    def delete(self, org_id, ids):
        if ids:
            self._col(org_id).delete(ids=list(ids))

    def query(self, org_id, vector, k, where=None):
        col = self._col(org_id)
        n = col.count()
        if n == 0:
            return []
        r = col.query(query_embeddings=[np.asarray(vector).tolist()], n_results=min(k, n), where=self._where(where))
        return [(i, 1.0 - d) for i, d in zip(r["ids"][0], r["distances"][0])]

    def count(self, org_id):
        return self._col(org_id).count()

    def drop_org(self, org_id):
        try:
            self.client.delete_collection(_cname(org_id))
        except Exception:  # noqa: BLE001
            pass


class FaissStore:
    backend = "faiss"

    def __init__(self):
        self.dir = _persist_dir() / "faiss"
        self.dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._state: dict[str, dict] = {}

    def ping(self):
        import faiss  # noqa: F401

    @staticmethod
    def _int_id(s: str) -> int:
        return int.from_bytes(hashlib.blake2b(s.encode(), digest_size=8).digest(), "big") >> 1

    def _load(self, org_id):
        name = _cname(org_id)
        if name in self._state:
            return self._state[name]
        import faiss
        ipath, mpath = self.dir / f"{name}.index", self.dir / f"{name}.json"
        if ipath.exists() and mpath.exists():
            st = {"index": faiss.read_index(str(ipath)), "meta": json.loads(mpath.read_text())}
        else:
            dim = get_embedder().dim
            st = {"index": faiss.IndexIDMap2(faiss.IndexFlatIP(dim)), "meta": {}}
        self._state[name] = st
        return st

    def _save(self, org_id, st):
        import faiss
        name = _cname(org_id)
        faiss.write_index(st["index"], str(self.dir / f"{name}.index"))
        (self.dir / f"{name}.json").write_text(json.dumps(st["meta"]))

    def upsert(self, org_id, ids, vectors, metadatas):
        if not ids:
            return
        with self._lock:
            st = self._load(org_id)
            iid = np.asarray([self._int_id(i) for i in ids], dtype=np.int64)
            st["index"].remove_ids(iid)
            st["index"].add_with_ids(np.ascontiguousarray(vectors, dtype=np.float32), iid)
            for i, m in zip(ids, metadatas):
                st["meta"][i] = m
            self._save(org_id, st)

    def delete(self, org_id, ids):
        with self._lock:
            st = self._load(org_id)
            st["index"].remove_ids(np.asarray([self._int_id(i) for i in ids], dtype=np.int64))
            for i in ids:
                st["meta"].pop(i, None)
            self._save(org_id, st)

    def query(self, org_id, vector, k, where=None):
        with self._lock:
            st = self._load(org_id)
            if st["index"].ntotal == 0:
                return []
            by_int = {self._int_id(i): i for i in st["meta"]}
            n = st["index"].ntotal if where else min(k, st["index"].ntotal)
            scores, ids = st["index"].search(np.ascontiguousarray([vector], dtype=np.float32), n)
        out = []
        for s, i in zip(scores[0], ids[0]):
            cid = by_int.get(int(i))
            if cid is None or i < 0:
                continue
            if where and any(st["meta"][cid].get(a) != b for a, b in where.items()):
                continue
            out.append((cid, float(s)))
            if len(out) >= k:
                break
        return out

    def count(self, org_id):
        return self._load(org_id)["index"].ntotal

    def drop_org(self, org_id):
        with self._lock:
            self._state.pop(_cname(org_id), None)
            for ext in ("index", "json"):
                (self.dir / f"{_cname(org_id)}.{ext}").unlink(missing_ok=True)


_init_lock = threading.Lock()
_stores: dict = {}


def get_vector_store(backend: str | None = None):
    """Process-wide singleton per backend. Creation is serialized: concurrent first requests must not build several clients."""
    b = backend or settings.vector_backend
    st = _stores.get(b)
    if st is None:
        with _init_lock:
            st = _stores.get(b)
            if st is None:
                st = _stores[b] = FaissStore() if b == "faiss" else ChromaStore()
    return st


get_vector_store.cache_clear = lambda: _stores.clear()  # keeps the old lru_cache API used by tests
