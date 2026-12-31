import importlib.util
import logging
import threading
from collections.abc import Sequence
from typing import Any, Protocol

import numpy as np

from app.ml.finbert import ModelUnavailable

logger = logging.getLogger(__name__)

DEFAULT_EMBEDDING_MODEL = "sentence-transformers/all-MiniLM-L6-v2"  # Apache-2.0, ~90 MB


def sentence_transformers_installed() -> bool:
    return importlib.util.find_spec("sentence_transformers") is not None


class Embedder(Protocol):
    name: str

    def encode(self, texts: Sequence[str]) -> np.ndarray:
        """L2-normalised float32 vectors, one row per text (so a dot product is cosine similarity)."""
        ...


class SentenceTransformerEmbedder:
    def __init__(self, model_name: str = DEFAULT_EMBEDDING_MODEL, batch_size: int = 32) -> None:
        self.name = model_name
        self.batch_size = batch_size
        self._model: Any = None
        self._lock = threading.Lock()

    def _ensure_loaded(self) -> None:
        if self._model is not None:
            return
        with self._lock:
            if self._model is not None:
                return
            if not sentence_transformers_installed():
                raise ModelUnavailable("sentence-transformers is not installed; see requirements-ml.txt")
            try:
                from sentence_transformers import SentenceTransformer

                self._model = SentenceTransformer(self.name, device="cpu")
            except Exception as exc:
                raise ModelUnavailable(
                    f"could not load embedding model '{self.name}': {type(exc).__name__}: {exc}"
                ) from exc
            logger.info("embedding model loaded", extra={"model": self.name})

    def encode(self, texts: Sequence[str]) -> np.ndarray:
        self._ensure_loaded()
        with self._lock:
            vectors = self._model.encode(
                list(texts), batch_size=self.batch_size, normalize_embeddings=True,
                show_progress_bar=False, convert_to_numpy=True,
            )  # fmt: skip
        return np.asarray(vectors, dtype=np.float32)


class SemanticProfiles:
    """Embeds company and sector descriptions once, then scores articles against them."""

    def __init__(self, embedder: Embedder, company_profiles: dict[int, str], sector_profiles: dict[str, str]) -> None:
        self.embedder = embedder
        self._company_ids = list(company_profiles)
        self._sector_names = list(sector_profiles)
        self._company_texts = [company_profiles[i] for i in self._company_ids]
        self._sector_texts = [sector_profiles[n] for n in self._sector_names]
        self._company_matrix: np.ndarray | None = None
        self._sector_matrix: np.ndarray | None = None
        self._lock = threading.Lock()

    def _ensure(self) -> None:
        with self._lock:
            if self._company_matrix is None:
                both = self.embedder.encode([*self._company_texts, *self._sector_texts])
                self._company_matrix = both[: len(self._company_texts)]
                self._sector_matrix = both[len(self._company_texts) :]

    def score_articles(self, texts: Sequence[str]) -> list[tuple[dict[int, float], dict[str, float]]]:
        """For each text: cosine similarity to every company profile and every sector profile."""
        self._ensure()
        assert self._company_matrix is not None and self._sector_matrix is not None
        vectors = self.embedder.encode(list(texts))
        company_sims = vectors @ self._company_matrix.T
        sector_sims = vectors @ self._sector_matrix.T
        return [
            (
                {cid: float(company_sims[i, j]) for j, cid in enumerate(self._company_ids)},
                {name: float(sector_sims[i, j]) for j, name in enumerate(self._sector_names)},
            )
            for i in range(len(texts))
        ]
