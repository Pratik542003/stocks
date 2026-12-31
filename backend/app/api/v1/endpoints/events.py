from typing import Annotated

from fastapi import APIRouter, Query

from app.api.deps import DbSession, Pagination
from app.api.v1.serializers import article_reads
from app.models.enums import EventType
from app.repositories.impact import ImpactRepository
from app.schemas.common import Page
from app.schemas.events import EventListItem
from app.schemas.impact import EventTypeInfo
from app.services.impact.events import EVENT_ORDER, EVENTS

router = APIRouter(prefix="/events", tags=["Events"])


@router.get(
    "/types",
    response_model=list[EventTypeInfo],
    summary="The event types, their variants, importance and typical horizon",
)
async def event_types(session: DbSession) -> list[EventTypeInfo]:
    counts = await ImpactRepository(session).event_counts()
    return [
        EventTypeInfo(
            event_type=e, scope=EVENTS[e].scope, importance=EVENTS[e].importance, typical_horizon=EVENTS[e].horizon,
            variants=[v.name for v in EVENTS[e].variants], variant_description=EVENTS[e].label,
            description=EVENTS[e].description, article_count=counts.get(e, 0),
        )
        for e in EVENT_ORDER
    ]  # fmt: skip


@router.get(
    "",
    response_model=Page[EventListItem],
    summary="Classified events in recent news, newest first",
    description="Each item is one event classification of one (non-duplicate) article. Classification "
    "is rule-based with optional embeddings; confidence is not a calibrated probability.",
)
async def list_events(
    session: DbSession,
    pagination: Pagination,
    event_type: Annotated[EventType | None, Query(description="Only this event type")] = None,
    primary_only: Annotated[bool, Query(description="Only each article's main event")] = True,
    min_confidence: Annotated[float, Query(ge=0, le=1)] = 0.45,
) -> Page[EventListItem]:
    rows, total = await ImpactRepository(session).list_events(
        offset=pagination.offset, limit=pagination.page_size, event_type=event_type,
        primary_only=primary_only, min_confidence=min_confidence,
    )  # fmt: skip
    reads = await article_reads(session, [a for _, a in rows])
    items = [
        EventListItem(
            event_type=e.event_type, confidence=e.confidence, variant=e.variant, method=e.method,
            is_primary=e.is_primary, magnitude=e.magnitude, is_hedged=e.is_hedged, article=read,
        )
        for (e, _), read in zip(rows, reads, strict=True)
    ]  # fmt: skip
    return Page.build(items, total, pagination)
