import importlib.util
import logging
import threading
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from app.ml.base import CANONICAL_LABELS, Probs, ensure_terminal_punctuation, normalise_probs

logger = logging.getLogger(__name__)


class ModelUnavailable(Exception):
    """The ML backend cannot be used (packages missing or weights cannot be loaded)."""


def map_labels(id2label: dict[int, str]) -> dict[str, int]:
    """Map canonical label -> output index using the model's own config.

    Different FinBERT variants order their outputs differently, so the order is never
    assumed. Raises if the model is not a positive/negative/neutral classifier.
    """
    mapping = {str(label).strip().lower(): int(idx) for idx, label in id2label.items()}
    if set(mapping) != set(CANONICAL_LABELS):
        raise ValueError(
            f"model labels {sorted(mapping)} are not positive/negative/neutral; "
            "choose a three-class sentiment model"
        )
    return mapping


def ml_packages_installed() -> bool:
    return all(importlib.util.find_spec(m) for m in ("torch", "transformers"))


class FinBertClassifier:
    """Hugging Face sequence-classification model (default ProsusAI/finbert) on CPU.

    Weights load lazily on first use (a download of roughly 440 MB the first time).
    Inference is serialised with a lock because one model instance is shared.
    """

    name: str
    description = "FinBERT financial-news sentiment classifier"

    def __init__(
        self,
        model_name: str = "ProsusAI/finbert",
        *,
        revision: str | None = None,
        max_length: int = 256,
        batch_size: int = 16,
        num_threads: int | None = None,
    ) -> None:
        self.name = model_name
        self.revision = revision
        self.max_length = max_length
        self.batch_size = batch_size
        self.num_threads = num_threads
        self._load_lock = threading.Lock()
        self._infer_lock = threading.Lock()
        self._tokenizer: Any = None
        self._model: Any = None
        self._torch: Any = None
        self._index: dict[str, int] = {}
        self._version = revision or "unresolved"

    @property
    def version(self) -> str:
        self._ensure_loaded()
        return self._version

    def artifact_uri(self) -> str | None:
        return f"huggingface:{self.name}"

    @property
    def is_loaded(self) -> bool:
        return self._model is not None

    def _ensure_loaded(self) -> None:
        if self._model is not None:
            return
        with self._load_lock:
            if self._model is not None:
                return
            if not ml_packages_installed():
                raise ModelUnavailable(
                    "torch and transformers are not installed; see requirements-ml.txt"
                )
            try:
                import torch
                from transformers import AutoModelForSequenceClassification, AutoTokenizer

                if self.num_threads:
                    torch.set_num_threads(self.num_threads)
                tokenizer = AutoTokenizer.from_pretrained(self.name, revision=self.revision)
                model = AutoModelForSequenceClassification.from_pretrained(
                    self.name, revision=self.revision
                )
                model.eval()
                index = map_labels(dict(model.config.id2label))
            except ValueError:
                raise
            except Exception as exc:  # network, disk, corrupt cache...
                raise ModelUnavailable(
                    f"could not load '{self.name}': {type(exc).__name__}: {exc}"
                ) from exc
            self._torch, self._tokenizer, self._model, self._index = torch, tokenizer, model, index
            self._version = self.revision or self._resolve_commit(model) or "unknown"
            logger.info("FinBERT loaded", extra={"model": self.name, "version": self._version})

    def _resolve_commit(self, model: Any) -> str | None:
        """Commit hash of the weights actually loaded, for reproducibility.

        Recent transformers no longer expose it on the config, but the Hugging Face cache path
        contains it: .../snapshots/<commit>/config.json.
        """
        commit = getattr(model.config, "_commit_hash", None)
        if commit:
            return str(commit)
        try:
            from huggingface_hub import try_to_load_from_cache

            cached = try_to_load_from_cache(self.name, "config.json")
            if isinstance(cached, str):
                return Path(cached).parent.name
        except Exception:  # best effort; "unknown" is an honest fallback
            logger.warning("could not resolve model commit hash", extra={"model": self.name})
        return None

    def predict_proba(self, texts: Sequence[str]) -> list[Probs]:
        self._ensure_loaded()
        torch = self._torch
        texts = [ensure_terminal_punctuation(t) for t in texts]
        out: list[Probs] = []
        with self._infer_lock:
            for start in range(0, len(texts), self.batch_size):
                chunk = list(texts[start : start + self.batch_size])
                encoded = self._tokenizer(
                    chunk,
                    padding=True,
                    truncation=True,
                    max_length=self.max_length,
                    return_tensors="pt",
                )
                with torch.inference_mode():
                    logits = self._model(**encoded).logits
                    probs = torch.softmax(logits, dim=-1).tolist()
                for row in probs:
                    out.append(
                        normalise_probs(
                            (row[self._index["positive"]], row[self._index["negative"]],
                             row[self._index["neutral"]])
                        )  # fmt: skip
                    )
        return out
