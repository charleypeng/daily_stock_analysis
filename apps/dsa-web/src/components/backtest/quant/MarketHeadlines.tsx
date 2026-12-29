import { useEffect, useRef, useState } from 'react';
import { ArrowUpRight, Newspaper } from 'lucide-react';
import { quantApi } from '../../../api/quant';
import type { LabText } from '../../../locales/quantLab';
import type { MarketNews } from '../../../types/quant';
import { Button } from '../../common';
import { utc } from './format';

export function MarketHeadlines({ symbol, text }: { symbol: string; text: LabText }) {
  const [status, setStatus] = useState<'loading' | 'error' | 'ready' | 'idle'>('idle');
  const [news, setNews] = useState<MarketNews>();
  const pending = useRef<AbortController | null>(null);
  useEffect(() => () => pending.current?.abort(), []);
  async function load() {
    pending.current?.abort();
    const control = new AbortController();
    pending.current = control;
    setStatus('loading');
    try {
      const result = await quantApi.news(symbol, control.signal);
      if (!control.signal.aborted) {
        setNews(result);
        setStatus('ready');
      }
    } catch {
      if (!control.signal.aborted) setStatus('error');
    }
  }
  return (
    <div className="border-t border-border pt-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="flex items-center gap-2 text-sm font-semibold"><Newspaper size={15} />{text.news}</h3>
        <Button onClick={load} variant="ghost" size="sm" isLoading={status === 'loading'}>
          {status === 'error' ? text.retry : text.getNews}
        </Button>
      </div>
      {status === 'error' && <p className="text-xs text-danger" role="alert">{text.newsError}</p>}
      {status === 'ready' && !news?.items.length && <p className="text-xs text-muted-text">{text.noNews}</p>}
      {status === 'ready' && news?.items.map(item => (
        <a key={item.url} href={item.url} target="_blank" rel="noreferrer noopener"
          className="block border-t border-border/60 py-2.5 text-sm leading-5 [overflow-wrap:anywhere] hover:text-primary">
          {item.title} <ArrowUpRight size={14} className="inline" />
          <div className="mt-1 text-xs text-muted-text">
            {item.publisher} · {item.publishedAt ? text.published : text.seen} {utc(item.publishedAt || item.seenAt!)} UTC
          </div>
        </a>
      ))}
    </div>
  );
}
