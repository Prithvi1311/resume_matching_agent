"""rag_search.py - hybrid resume search, carried over from Milestone 2 (helix-rag).

Same recipe as Milestone 2: section-aware chunks -> embeddings + BM25 -> reciprocal rank fusion (RRF).
Differences: the documents are resumes, results are grouped per candidate, there are no access roles,
and vectors live in a numpy array, because a few hundred chunks need no vector database.
"""
from __future__ import annotations

import logging
import math
import os
import re

import numpy as np

log = logging.getLogger("rag_search")
RRF_K = 60
STOPWORDS = set("a an the and or of to in on for at by with from is are was were be been has have had it its this that as i we you he she they who which experience years candidate candidates find".split())


def tokenize(text: str) -> list[str]:
    toks = re.findall(r"[a-z0-9][a-z0-9+#]*(?:\.[a-z0-9]+)*", text.lower())
    return [t[:-1] if len(t) > 4 and t.endswith("s") and not t.endswith("ss") else t for t in toks if t not in STOPWORDS]


class BM25:
    def __init__(self, docs: list[list[str]], k1=1.5, b=0.75):
        self.k1, self.b, self.N = k1, b, len(docs)
        self.len = [len(d) for d in docs]
        self.avg = sum(self.len) / max(self.N, 1) or 1
        self.tf = [{t: d.count(t) for t in set(d)} for d in docs]
        df: dict[str, int] = {}
        for tf in self.tf:
            for t in tf:
                df[t] = df.get(t, 0) + 1
        self.idf = {t: math.log(1 + (self.N - n + .5) / (n + .5)) for t, n in df.items()}

    def scores(self, query: list[str]) -> np.ndarray:
        s = np.zeros(self.N)
        for i, tf in enumerate(self.tf):
            for t in query:
                if t in tf:
                    s[i] += self.idf[t] * tf[t] * (self.k1 + 1) / (tf[t] + self.k1 * (1 - self.b + self.b * self.len[i] / self.avg))
        return s


class Embedder:
    """'st' = all-MiniLM-L6-v2 (needs sentence-transformers), 'lsa' = offline TF-IDF + SVD."""

    def __init__(self, texts: list[str], backend: str | None = None):
        self.backend = backend or os.getenv("EMBED_BACKEND", "lsa")
        if self.backend == "st":
            try:
                from sentence_transformers import SentenceTransformer
                self.model = SentenceTransformer("sentence-transformers/all-MiniLM-L6-v2")
            except Exception as e:  # not installed, or the model cannot be downloaded
                log.warning("MiniLM unavailable (%s). Using offline LSA embeddings.", e)
                self.backend = "lsa"
        if self.backend != "st":
            from sklearn.decomposition import TruncatedSVD
            from sklearn.feature_extraction.text import TfidfVectorizer
            self.tfidf = TfidfVectorizer(tokenizer=tokenize, token_pattern=None, lowercase=False, sublinear_tf=True)
            x = self.tfidf.fit_transform(texts)
            k = min(64, min(x.shape) - 1)
            self.svd = TruncatedSVD(n_components=k, random_state=42).fit(x) if k >= 2 else None

    def embed(self, texts: list[str]) -> np.ndarray:
        if self.backend == "st":
            v = np.asarray(self.model.encode(texts, show_progress_bar=False))
        else:
            x = self.tfidf.transform(texts)
            v = self.svd.transform(x) if self.svd else x.toarray()
        n = np.linalg.norm(v, axis=1, keepdims=True)
        return v / np.where(n == 0, 1, n)


class ResumeIndex:
    def __init__(self, profiles: dict[str, dict], backend: str | None = None):
        self.chunks: list[dict] = []
        for p in profiles.values():
            for section, rows in p["sections"].items():
                if section in ("header", "experience") or not rows:
                    continue
                self._add(p, section, " ".join(rows))
            for r in p["roles"]:
                self._add(p, "experience", f"{r['title']}, {r['company']}. " + " ".join(r["bullets"]))
        if not self.chunks:
            raise ValueError("There is no resume text to index")
        texts = [c["text"] for c in self.chunks]
        self.bm25 = BM25([tokenize(t) for t in texts])
        self.embedder = Embedder(texts, backend)
        self.vectors = self.embedder.embed(texts)

    def _add(self, p, section, text):
        self.chunks.append({"candidate_id": p["id"], "name": p["name"], "section": section, "text": text})

    def search(self, query: str, top_k: int | None = 5) -> list[dict]:
        """Best chunk per candidate, ordered by the fused semantic and keyword rank."""
        sem, key = self.vectors @ self.embedder.embed([query])[0], self.bm25.scores(tokenize(query))
        fused = np.zeros(len(self.chunks))
        for scores in (sem, key):
            order = [i for i in np.argsort(-scores, kind="stable") if scores[i] > 0]
            for rank, i in enumerate(order):
                fused[i] += 1 / (RRF_K + rank + 1)
        out, seen = [], set()
        for i in np.argsort(-fused, kind="stable"):
            c = self.chunks[i]
            if fused[i] > 0 and c["candidate_id"] not in seen:
                seen.add(c["candidate_id"])
                out.append({**c, "score": round(float(fused[i]), 5)})
        return out[:top_k]

    def search_many(self, queries: list[str]) -> dict[str, float]:
        """Fuse several queries (one per requirement). Returns relevance 0..1 per candidate, best first."""
        total: dict[str, float] = {}
        for q in queries:
            for rank, hit in enumerate(self.search(q, None)):
                total[hit["candidate_id"]] = total.get(hit["candidate_id"], 0) + 1 / (RRF_K + rank + 1)
        top = max(total.values(), default=1)
        return {k: round(v / top, 4) for k, v in sorted(total.items(), key=lambda x: -x[1])}
