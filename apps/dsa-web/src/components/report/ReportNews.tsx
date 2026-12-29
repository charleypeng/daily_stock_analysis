import type React from 'react';
import { useState, useEffect, useCallback, useRef } from 'react';
import { ExternalLink } from 'lucide-react';
import type { ParsedApiError } from '../../api/error';
import { getParsedApiError } from '../../api/error';
import { ApiErrorAlert, Card } from '../common';
import { DashboardPanelHeader, DashboardStateBlock } from '../dashboard';
import { historyApi } from '../../api/history';
import type { NewsCitation, NewsIntelItem, ReportLanguage } from '../../types/analysis';
import { getReportText, normalizeReportLanguage } from '../../utils/reportLanguage';

interface ReportNewsProps {
  recordId?: number;  // 分析历史记录主键 ID
  citations?: NewsCitation[] | null;
  limit?: number;
  language?: ReportLanguage;
}

const NEWS_SOURCE_TEXT = {
  zh: {
    heading: '本次分析的新闻来源',
    noFurther: '暂无其他相关资讯',
    published: '发布',
    retrieved: '获取',
    checked: '已核对网页',
    searchOnly: '仅搜索结果',
    sourceLabel: '参考阅读',
    sourceHint: '这里也可能包含分析后补查或历史匹配的资讯。本次分析收到了哪些数据，请看下方运行状态。',
  },
  en: {
    heading: 'News sources for this analysis',
    noFurther: 'No additional news',
    published: 'Published',
    retrieved: 'Retrieved',
    checked: 'Page checked',
    searchOnly: 'Search result only',
    sourceLabel: 'Further reading',
    sourceHint: 'This list may include later searches or historical matches. See Run Status for analysis inputs.',
  },
  ko: {
    heading: '이번 분석의 뉴스 출처',
    noFurther: '추가 관련 뉴스가 없습니다',
    published: '게시',
    retrieved: '수집',
    checked: '웹페이지 확인',
    searchOnly: '검색 결과만',
    sourceLabel: '참고 자료',
    sourceHint: '분석 후 검색 결과나 과거 뉴스가 포함될 수 있습니다. 분석 입력은 실행 상태에서 확인하세요.',
  },
} as const;

function isValidCitation(item: NewsCitation): boolean {
  try {
    const url = new URL(item.url);
    return url.protocol === 'https:' && url.host === item.source && !url.username && !url.password
      && Number.isFinite(Date.parse(item.publishedAt || item.retrievedAt));
  } catch {
    return false;
  }
}

function citationTime(stamp: string): string {
  if (stamp.length === 10) return stamp;
  return new Date(stamp).toISOString().slice(0, 16).replace('T', ' ') + ' UTC';
}

/**
 * 资讯区组件 - 终端风格
 */
export const ReportNews: React.FC<ReportNewsProps> = ({ recordId, citations, limit = 8, language = 'zh' }) => {
  const reportLanguage = normalizeReportLanguage(language);
  const sourceText = NEWS_SOURCE_TEXT[reportLanguage];
  const sources = (citations ?? []).filter(isValidCitation);
  if (!recordId && !sources.length) {
    return null;
  }

  return (
    <Card variant="bordered" padding="md" className="home-panel-card">
      {sources.length > 0 && (
        <section aria-label={sourceText.heading} className={recordId ? 'mb-5' : undefined}>
          <DashboardPanelHeader eyebrow="Magpie" title={sourceText.heading} />
          <ul className="space-y-2">
            {sources.map((item) => {
              const stamp = item.publishedAt || item.retrievedAt;
              return (
                <li key={item.evidenceId} className="home-subpanel p-3 text-left">
                  <a
                    href={item.url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="inline-flex max-w-full items-start gap-2 text-sm font-medium leading-6 text-foreground hover:underline"
                  >
                    <span className="min-w-0 break-words">{item.title}</span>
                    <ExternalLink aria-hidden="true" className="home-accent-link mt-1 h-3.5 w-3.5 shrink-0" />
                  </a>
                  <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs leading-5 text-muted-text">
                    <span>{item.source}</span>
                    <time dateTime={stamp} title={stamp}>
                      {item.publishedAt ? sourceText.published : sourceText.retrieved} {citationTime(stamp)}
                    </time>
                    <span className="home-accent-chip px-2">{item.pageVerified ? sourceText.checked : sourceText.searchOnly}</span>
                  </div>
                </li>
              );
            })}
          </ul>
        </section>
      )}
      {recordId ? (
        <RelatedNews
          key={recordId}
          recordId={recordId}
          language={reportLanguage}
          limit={limit}
          sources={sources}
        />
      ) : null}
    </Card>
  );
};

interface RelatedNewsProps {
  recordId: number;
  limit: number;
  language: ReportLanguage;
  sources: NewsCitation[];
}

const RelatedNews: React.FC<RelatedNewsProps> = ({ recordId, language: reportLanguage, limit, sources }) => {
  const text = getReportText(reportLanguage);
  const sourceText = NEWS_SOURCE_TEXT[reportLanguage];
  const [isLoading, setIsLoading] = useState(false);
  const [items, setItems] = useState<NewsIntelItem[]>([]);
  const [error, setError] = useState<ParsedApiError | null>(null);
  const requestIdRef = useRef(0);

  const fetchNews = useCallback(async () => {
    const requestId = requestIdRef.current + 1;
    requestIdRef.current = requestId;
    setIsLoading(true);
    setError(null);

    try {
      const response = await historyApi.getNews(recordId, limit);
      if (requestIdRef.current !== requestId) return;
      setItems(response.items || []);
    } catch (err) {
      if (requestIdRef.current !== requestId) return;
      setError(getParsedApiError(err));
    } finally {
      if (requestIdRef.current === requestId) {
        setIsLoading(false);
      }
    }
  }, [recordId, limit]);

  useEffect(() => {
    requestIdRef.current += 1;
    void fetchNews();

    return () => {
      requestIdRef.current += 1;
    };
  }, [recordId, fetchNews]);

  const citedUrls = new Set(sources.map((source) => source.url));
  const related = items.filter((item) => !item.url || !citedUrls.has(item.url.split(/[?#]/)[0]));

  return (
    <>
      <DashboardPanelHeader
        eyebrow={text.newsFeed}
        title={text.relatedNews}
        actions={(
          <div className="flex items-center gap-2">
            {isLoading ? (
              <div className="home-spinner h-3.5 w-3.5 animate-spin border-2" aria-hidden="true" />
            ) : null}
            <span className="home-accent-chip px-2 py-0.5 text-xs text-muted-text">
              {sourceText.sourceLabel}
            </span>
            <button
              type="button"
              onClick={() => void fetchNews()}
              className="home-accent-link text-xs"
              aria-label={text.refresh}
            >
              {text.refresh}
            </button>
          </div>
        )}
      />
      <p className="mb-3 text-xs leading-5 text-muted-text">
        {sourceText.sourceHint}
      </p>

      {error && !isLoading && (
        <ApiErrorAlert
          error={error}
          actionLabel={text.retry}
          onAction={() => void fetchNews()}
          dismissLabel={text.dismiss}
        />
      )}

      {isLoading && !error && (
        <DashboardStateBlock
          compact
          loading
          title={text.loadingNews}
        />
      )}

      {!isLoading && !error && related.length === 0 && (
        <DashboardStateBlock
          compact
          title={sources.length ? sourceText.noFurther : text.noNews}
          description={text.noNewsDescription}
          icon={(
            <svg className="h-4 w-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.5} d="M19 14l-7-7m0 0l-7 7m7-7v18" />
            </svg>
          )}
        />
      )}

      {!isLoading && !error && related.length > 0 && (
        <div className="space-y-3 text-left">
          {related.map((item, index) => (
            <div
              key={`${item.title}-${index}`}
              className="home-subpanel home-news-item group p-4"
            >
              <div className="flex items-start justify-between gap-3">
                <div className="flex-1 min-w-0 text-left">
                  <p className="home-news-title text-sm font-medium leading-6 text-foreground text-left">
                    {item.title}
                  </p>
                  {item.snippet && (
                    <p className="home-news-snippet mt-2 text-sm leading-6 text-secondary-text text-left overflow-hidden [display:-webkit-box] [-webkit-line-clamp:3] [-webkit-box-orient:vertical]">
                      {item.snippet}
                    </p>
                  )}
                </div>
                {item.url && (
                  <a
                    href={item.url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="home-accent-pill-link shrink-0 whitespace-nowrap px-2.5 py-1 text-xs"
                    aria-label={text.openLink}
                  >
                    {text.openLink}
                    <svg className="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                      <path
                        strokeLinecap="round"
                        strokeLinejoin="round"
                        strokeWidth={2}
                        d="M14 3h7m0 0v7m0-7L10 14"
                      />
                    </svg>
                  </a>
                )}
              </div>
            </div>
          ))}
        </div>
      )}
    </>
  );
};
