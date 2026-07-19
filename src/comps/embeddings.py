"""Sentence embeddings for listings.

The model is multilingual because Buyee listings are titled in Japanese
("Rick Owens リックオウエンス ラムレザー ...") — an English-only model
would embed those into a garbage corner of the space and cross-market
comps would never match. paraphrase-multilingual-MiniLM-L12-v2 keeps
Japanese and English descriptions of the same garment close together
while staying small enough to run on a laptop CPU.

The model is loaded lazily and cached at module level: importing this
module stays cheap, and the ~500 MB download/load cost is paid on first
embed only.
"""

from __future__ import annotations

import numpy as np

from src.db.models import Listing

MODEL_NAME = "paraphrase-multilingual-MiniLM-L12-v2"

_model = None


def get_model():
    global _model
    if _model is None:
        from sentence_transformers import SentenceTransformer

        _model = SentenceTransformer(MODEL_NAME)
    return _model


def embedding_text(listing: Listing) -> str:
    """The text a listing is embedded from. Brand and title carry the
    signal; size/condition are appended so near-identical items in
    different states stay distinguishable."""
    parts = [
        listing.brand or "",
        (listing.title or "").strip(),
    ]
    if listing.size:
        parts.append(f"size {listing.size}")
    if listing.condition:
        parts.append(str(listing.condition))
    return " | ".join(p for p in parts if p)


def embed_texts(texts: list[str]) -> np.ndarray:
    """Embed a batch of texts into L2-normalized float32 vectors, so
    cosine similarity is a plain dot product."""
    model = get_model()
    vectors = model.encode(texts, normalize_embeddings=True, show_progress_bar=False)
    return np.asarray(vectors, dtype=np.float32)
