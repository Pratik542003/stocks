from app.models.enums import ClassificationMethod, EventType
from app.schemas.common import APIModel
from app.schemas.news import NewsArticleRead


class EventListItem(APIModel):
    event_type: EventType
    confidence: float
    variant: str | None
    method: ClassificationMethod
    is_primary: bool
    magnitude: float | None
    is_hedged: bool
    article: NewsArticleRead
