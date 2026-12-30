import threading
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from fastapi.concurrency import run_in_threadpool

from app.core.config import Settings
from app.core.exceptions import AppError
from app.ml.base import SentimentClassifier
from app.ml.finbert import FinBertClassifier, ModelUnavailable, ml_packages_installed
from app.ml.lexicon import LexiconClassifier
from app.services.sentiment.explain import occlusion_attribution
from app.services.sentiment.types import SentimentPrediction, build_prediction

DEFAULT_FINBERT = "ProsusAI/finbert"
DEFAULT_FINBERT_LICENSE = "CC BY-NC-SA 4.0 (non-commercial use only)"


class SentimentUnavailable(AppError):
    def __init__(self, message: str) -> None:
        super().__init__(503, "sentiment_unavailable", message)


@dataclass(frozen=True)
class ModelDescriptor:
    name: str
    version: str
    backend: str  # "finbert" | "lexicon"
    task: str = "sentiment"
    artifact_uri: str | None = None
    description: str | None = None
    metrics: dict[str, Any] = field(default_factory=dict)


class SentimentEngine:
    """Owns the classifier. Weights load lazily on first use, never at import or app start."""

    def __init__(self, settings: Settings, classifier: SentimentClassifier | None = None) -> None:
        self.settings = settings
        self._classifier = classifier
        self._lock = threading.Lock()

    @property
    def backend(self) -> str:
        if self._classifier is not None:
            return "lexicon" if isinstance(self._classifier, LexiconClassifier) else "finbert"
        choice = self.settings.sentiment_backend
        if choice == "auto":
            return "finbert" if ml_packages_installed() else "lexicon"
        return choice

    @property
    def classifier(self) -> SentimentClassifier:
        with self._lock:
            if self._classifier is None:
                if self.backend == "lexicon":
                    self._classifier = LexiconClassifier()
                else:
                    s = self.settings
                    self._classifier = FinBertClassifier(
                        s.finbert_model_name,
                        revision=s.finbert_revision,
                        max_length=s.sentiment_max_length,
                        batch_size=s.sentiment_batch_size,
                        num_threads=s.torch_num_threads,
                    )
            return self._classifier

    @property
    def is_loaded(self) -> bool:
        c = self._classifier
        return c is not None and (not isinstance(c, FinBertClassifier) or c.is_loaded)

    def _describe_blocking(self) -> ModelDescriptor:
        c = self.classifier
        try:
            version = c.version  # may load FinBERT weights
        except ModelUnavailable as exc:
            raise SentimentUnavailable(str(exc)) from exc
        metrics: dict[str, Any] = {"device": "cpu"}
        description = c.description
        if isinstance(c, FinBertClassifier):
            metrics.update(max_length=c.max_length, batch_size=c.batch_size)
            if c.name == DEFAULT_FINBERT:
                metrics["license"] = DEFAULT_FINBERT_LICENSE
                description = f"{c.description} ({c.name}); license {DEFAULT_FINBERT_LICENSE}"
        return ModelDescriptor(
            name=c.name,
            version=version,
            backend=self.backend,
            artifact_uri=c.artifact_uri(),
            description=description,
            metrics=metrics,
        )

    async def describe(self) -> ModelDescriptor:
        return await run_in_threadpool(self._describe_blocking)

    def _predict_blocking(
        self, texts: Sequence[str], explain: bool
    ) -> list[SentimentPrediction]:
        c = self.classifier
        try:
            probs = c.predict_proba(texts)
        except ModelUnavailable as exc:
            raise SentimentUnavailable(str(exc)) from exc
        predictions = [build_prediction(p, c.name) for p in probs]
        if explain:
            for i, text in enumerate(texts):
                words = occlusion_attribution(text, c.predict_proba)
                predictions[i] = SentimentPrediction(
                    **{**predictions[i].__dict__, "top_words": words}
                )
        return predictions

    async def predict(
        self, texts: Sequence[str], *, explain: bool = False
    ) -> list[SentimentPrediction]:
        """Classify texts in a worker thread. Identical texts are classified once."""
        if not texts:
            return []
        unique = list(dict.fromkeys(texts))
        results = await run_in_threadpool(self._predict_blocking, unique, explain)
        lookup = dict(zip(unique, results, strict=True))
        return [lookup[t] for t in texts]
