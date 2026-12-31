import logging
import threading
from collections.abc import Sequence
from typing import Any, Protocol

from app.ml.finbert import ModelUnavailable, ml_packages_installed
from app.services.entity_detection.types import NerSpan

logger = logging.getLogger(__name__)

DEFAULT_NER_MODEL = "dslim/bert-base-NER"  # MIT licence; labels ORG, PER, LOC, MISC


class NerBackend(Protocol):
    name: str

    def extract(self, texts: Sequence[str]) -> list[list[NerSpan]]: ...


class TransformersNer:
    """Named-entity recogniser on CPU. Used as *evidence* (is this span an organisation or a
    person/place?) and to resolve unfamiliar company spellings, never as the sole decision."""

    def __init__(self, model_name: str = DEFAULT_NER_MODEL, batch_size: int = 8) -> None:
        self.name = model_name
        self.batch_size = batch_size
        self._pipe: Any = None
        self._lock = threading.Lock()

    def _ensure_loaded(self) -> None:
        if self._pipe is not None:
            return
        with self._lock:
            if self._pipe is not None:
                return
            if not ml_packages_installed():
                raise ModelUnavailable("torch and transformers are not installed; see requirements-ml.txt")
            try:
                from transformers import pipeline

                self._pipe = pipeline(
                    "token-classification", model=self.name, aggregation_strategy="simple", device=-1
                )
            except Exception as exc:
                raise ModelUnavailable(f"could not load NER model '{self.name}': {type(exc).__name__}: {exc}") from exc
            logger.info("NER model loaded", extra={"model": self.name})

    def extract(self, texts: Sequence[str]) -> list[list[NerSpan]]:
        if not texts:
            return []
        self._ensure_loaded()
        with self._lock:
            raw = self._pipe(list(texts), batch_size=self.batch_size)
        if texts and raw and isinstance(raw[0], dict):  # a single text returns a flat list
            raw = [raw]
        return [self._merge(text, spans) for text, spans in zip(texts, raw, strict=True)]

    @staticmethod
    def _merge(text: str, spans: list[dict[str, Any]]) -> list[NerSpan]:
        """Join word-piece fragments of one entity ("In" + "##fosys") and take the span text
        from the original string, so offsets and wording are exact."""
        merged: list[NerSpan] = []
        for e in sorted(spans, key=lambda s: int(s["start"])):
            label, start, end = str(e["entity_group"]).upper(), int(e["start"]), int(e["end"])
            score = float(e["score"])
            if merged and merged[-1].label == label and start <= merged[-1].end:
                prev = merged.pop()
                start, score = prev.start, min(prev.score, score)
            merged.append(NerSpan(label, start, end, text[start:end], score))
        return merged
