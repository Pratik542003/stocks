from collections.abc import Sequence

from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.impact_serializers import stored_assessment_read, stored_impact
from app.models.analysis import StockImpactAssessment
from app.models.entities import ArticleCompanyMention, ArticleSectorTag
from app.models.news import NewsArticle
from app.repositories.entities import EntityRepository
from app.repositories.impact import ImpactRepository
from app.repositories.sentiment import SentimentRepository
from app.schemas.entities import AssessmentItem
from app.schemas.entity_base import DetectedCompany, DetectedSector
from app.schemas.news import NewsArticleDetail, NewsArticleRead
from app.schemas.sentiment import SentimentDetail, SentimentSummary
from app.services.impact.engine import LEVEL_RANK


def detected_company(m: ArticleCompanyMention, *, evidence: bool) -> DetectedCompany:
    return DetectedCompany(
        ticker=m.company.ticker,
        name=m.company.name,
        sector=m.company.sector.name if m.company.sector else None,
        match_type=m.match_type,
        matched_text=m.matched_text,
        confidence=m.confidence,
        relevance=m.relevance_score,
        mention_count=m.mention_count,
        in_title=m.in_title,
        evidence=m.evidence if evidence else None,
    )


def detected_sector(t: ArticleSectorTag, *, evidence: bool) -> DetectedSector:
    return DetectedSector(
        name=t.sector.name,
        slug=t.sector.slug,
        score=t.score,
        sources=t.sources,
        evidence=t.evidence if evidence else None,
    )


async def assessment_items(session: AsyncSession, rows: Sequence[tuple[StockImpactAssessment, NewsArticle]]) -> list[AssessmentItem]:
    """Impact estimates with the article's headline, source and tone attached."""
    ids = list({a.id for _, a in rows})
    sentiments = await SentimentRepository(session).current_sentiments(ids)
    events = await ImpactRepository(session).events_for(ids)
    items: list[AssessmentItem] = []
    for assessment, article in rows:
        base = stored_assessment_read(assessment, evidence=False)
        variant = next((e.variant for e in events.get(article.id, []) if e.event_type == assessment.event_type), None)
        sent = sentiments.get(article.id)
        items.append(
            AssessmentItem(
                **base.model_dump(), article_id=article.id, headline=article.title, published_at=article.published_at,
                source=article.source.name, event_variant=variant, sentiment=sent[0].label if sent else None,
            )
        )  # fmt: skip
    return items


async def article_reads(
    session: AsyncSession, articles: Sequence[NewsArticle]
) -> list[NewsArticleRead]:
    """Articles with their sentiment and detected companies/sectors attached (list view)."""
    ids = [a.id for a in articles]
    sentiments = await SentimentRepository(session).current_sentiments(ids)
    entities = EntityRepository(session)
    impact = ImpactRepository(session)
    mentions = await entities.mentions_for_articles(ids)
    tags = await entities.sector_tags_for_articles(ids)
    events = await impact.events_for(ids)
    assessments = await impact.assessments_for_articles(ids)
    items: list[NewsArticleRead] = []
    for article in articles:
        item = NewsArticleRead.model_validate(article)
        if article.id in sentiments:
            item.sentiment = SentimentSummary.from_rows(*sentiments[article.id])
        item.companies = [detected_company(m, evidence=False) for m in mentions.get(article.id, [])]
        item.sectors = [detected_sector(t, evidence=False) for t in tags.get(article.id, [])]
        primary = next((e for e in events.get(article.id, []) if e.is_primary), None)
        if primary:
            item.event_type, item.event_variant = primary.event_type, primary.variant
        rows = assessments.get(article.id, [])
        if rows:
            item.impact_level = max((a.impact_level for a in rows), key=lambda lv: LEVEL_RANK[lv])
            item.affected_sectors = list(dict.fromkeys(a.sector.name for a in rows if a.company_id is None and a.sector))
        items.append(item)
    return items


async def article_detail(session: AsyncSession, article: NewsArticle) -> NewsArticleDetail:
    detail = NewsArticleDetail.model_validate(article)
    sentiments = await SentimentRepository(session).current_sentiments([article.id])
    if article.id in sentiments:
        detail.sentiment = SentimentDetail.from_rows(*sentiments[article.id])
    entities = EntityRepository(session)
    detail.companies = [
        detected_company(m, evidence=True)
        for m in (await entities.mentions_for_articles([article.id])).get(article.id, [])
    ]
    detail.sectors = [
        detected_sector(t, evidence=True)
        for t in (await entities.sector_tags_for_articles([article.id])).get(article.id, [])
    ]
    impact = ImpactRepository(session)
    events = (await impact.events_for([article.id])).get(article.id, [])
    assessments = await impact.assessments_for_article(article.id)
    primary = next((e for e in events if e.is_primary), None)
    if primary:
        detail.event_type, detail.event_variant = primary.event_type, primary.variant
    if assessments:
        detail.impact_level = max((a.impact_level for a in assessments), key=lambda lv: LEVEL_RANK[lv])
        detail.affected_sectors = list(dict.fromkeys(a.sector.name for a in assessments if a.company_id is None and a.sector))
    sent = sentiments.get(article.id)
    tone = (sent[0].label, round(100 * (sent[0].prob_positive - sent[0].prob_negative), 1)) if sent else (None, None)
    detail.impact = stored_impact(article.title, events, assessments, tone)
    return detail
