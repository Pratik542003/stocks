from collections.abc import Sequence

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.entities import ArticleCompanyMention, ArticleSectorTag
from app.models.news import NewsArticle
from app.repositories.entities import EntityRepository
from app.repositories.sentiment import SentimentRepository
from app.schemas.entity_base import DetectedCompany, DetectedSector
from app.schemas.news import NewsArticleDetail, NewsArticleRead
from app.schemas.sentiment import SentimentDetail, SentimentSummary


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


async def article_reads(
    session: AsyncSession, articles: Sequence[NewsArticle]
) -> list[NewsArticleRead]:
    """Articles with their sentiment and detected companies/sectors attached (list view)."""
    ids = [a.id for a in articles]
    sentiments = await SentimentRepository(session).current_sentiments(ids)
    entities = EntityRepository(session)
    mentions = await entities.mentions_for_articles(ids)
    tags = await entities.sector_tags_for_articles(ids)
    items: list[NewsArticleRead] = []
    for article in articles:
        item = NewsArticleRead.model_validate(article)
        if article.id in sentiments:
            item.sentiment = SentimentSummary.from_rows(*sentiments[article.id])
        item.companies = [detected_company(m, evidence=False) for m in mentions.get(article.id, [])]
        item.sectors = [detected_sector(t, evidence=False) for t in tags.get(article.id, [])]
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
    return detail
