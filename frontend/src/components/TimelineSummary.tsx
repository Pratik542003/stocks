import type { SentimentTimeline } from '@/api/types'
import { fmtNumber, fmtSigned, formatDate, scoreClass } from '@/lib/format'

import { LabelBar, SentimentChart } from './charts'
import { Notice, Stat } from './ui'

/** News sentiment over time. It is the tone of coverage, and never a price signal. */
export function TimelineSummary({ timeline, height = 220 }: { timeline: SentimentTimeline; height?: number }) {
  if (timeline.article_count === 0) {
    return (
      <Notice tone="info" title="No news found in this window">
        Nothing relevant was published (or analysed) for {timeline.subject} in the last {timeline.window_days} days. Try a longer range, or
        ingest and analyse more news.
      </Notice>
    )
  }
  const score = timeline.weighted_avg_sentiment_score
  return (
    <div className="space-y-4">
      <div className="grid grid-cols-2 gap-4 sm:grid-cols-4">
        <Stat
          label="Avg sentiment"
          value={<span className={scoreClass(score)}>{score === null || score === undefined ? '–' : fmtSigned(score, 1)}</span>}
          sub="−100 to +100, relevance-weighted"
        />
        <Stat label="Articles" value={timeline.article_count} sub={`${timeline.scored_article_count} scored`} />
        <Stat label="Avg model confidence" value={timeline.avg_confidence === null ? '–' : fmtNumber(timeline.avg_confidence * 100, 0) + '%'} />
        <Stat label="Coverage" value={`${formatDate(timeline.first_article_at)}`} sub={`to ${formatDate(timeline.last_article_at)}`} />
      </div>
      <SentimentChart daily={timeline.daily} height={height} />
      <LabelBar counts={timeline.label_counts as Record<string, number>} />
      {timeline.note && <p className="text-xs text-slate-500">{timeline.note}</p>}
    </div>
  )
}
