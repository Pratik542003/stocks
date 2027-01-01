import { Link } from 'react-router-dom'

import type { NewsArticle, StockNewsItem } from '@/api/types'
import { formatDateTime, timeAgo } from '@/lib/format'

import { Chip, EstimateTag, ImpactBadge, Pill, ScoreBar, SentimentBadge } from './badges'

type Article = NewsArticle | StockNewsItem

export function ArticleCard({ article, compact = false }: { article: Article; compact?: boolean }) {
  const { sentiment } = article
  const companies = (article.companies ?? []).filter((c) => c.relevance >= 0.3).slice(0, 5)
  const sectors = (article.sectors ?? []).slice(0, 3)
  return (
    <article className="card card-pad transition hover:border-slate-300">
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-slate-500">
        <span className="font-medium text-slate-700">{article.publisher ?? article.source.name}</span>
        <span aria-hidden>·</span>
        <time dateTime={article.published_at} title={formatDateTime(article.published_at)}>
          {timeAgo(article.published_at)}
        </time>
        <span className="hidden sm:inline">({formatDateTime(article.published_at)})</span>
        {article.published_at_precision === 'date' && (
          <Pill className="bg-slate-50 text-slate-500 ring-slate-200" title="The source gave a date but no time of day">
            date only
          </Pill>
        )}
        {article.is_sample && <Pill className="bg-fuchsia-100 text-fuchsia-900 ring-fuchsia-300">sample data</Pill>}
      </div>

      <h3 className="mt-1.5 text-[15px] font-semibold leading-snug text-slate-900">
        <Link to={`/news/${article.id}`} className="hover:text-brand-700 hover:underline">
          {article.title}
        </Link>
      </h3>

      {!compact && article.summary && <p className="mt-1 line-clamp-2 text-sm text-slate-600">{article.summary}</p>}

      <div className="mt-2.5 flex flex-wrap items-center gap-2">
        {sentiment && (
          <>
            <SentimentBadge label={sentiment.label} />
            <ScoreBar score={sentiment.sentiment_score} />
          </>
        )}
        {article.event_type && <Chip>{article.event_type}</Chip>}
        {article.impact_level && (
          <>
            <ImpactBadge level={article.impact_level} />
            <EstimateTag />
          </>
        )}
      </div>

      {(companies.length > 0 || sectors.length > 0) && (
        <div className="mt-2 flex flex-wrap items-center gap-1.5 text-xs">
          {companies.map((c) => (
            <Link key={c.ticker} to={`/stocks/${c.ticker}`} title={c.name} className="rounded-md bg-brand-50 px-1.5 py-0.5 font-medium text-brand-700 hover:bg-brand-100">
              {c.ticker}
            </Link>
          ))}
          {sectors.map((s) => (
            <Link key={s.slug} to={`/sectors/${s.slug}`} className="rounded-md bg-slate-100 px-1.5 py-0.5 text-slate-700 hover:bg-slate-200">
              {s.name}
            </Link>
          ))}
        </div>
      )}
    </article>
  )
}
