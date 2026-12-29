
import { useEffect, useState } from 'react';
import { Activity, Pause } from 'lucide-react';
import { quantApi } from '../../../api/quant';
import type { LabText } from '../../../locales/quantLab';
import type { MarketQuote } from '../../../types/quant';
import { Button } from '../../common';
import { formatQuantity, number, pct, price, tone, utc } from './format';

interface Props {
  symbol: string;
  provider: string;
  text: LabText;
}

function QuoteSnapshot({ symbol, provider, text }: Props) {
  const [view, setView] = useState<MarketQuote | 'failed'>();
  useEffect(() => {
    let request: AbortController | undefined;
    let next: ReturnType<typeof setTimeout>;
    let expiry: ReturnType<typeof setTimeout>;

    function pause() {
      request?.abort();
      clearTimeout(next);
      clearTimeout(expiry);
    }

    async function poll() {
      const controller = new AbortController();
      request = controller;
      try {
        const quote = await quantApi.quote(symbol, provider, controller.signal);
        if (controller.signal.aborted) return;
        if (quote.instrument.symbol !== symbol || (quote.instrument.kind === 'spot' && quote.source !== provider)) {
          throw new Error('Unexpected quote identity');
        }
        clearTimeout(expiry);
        const time = quote.eventTime ? Date.parse(quote.eventTime) : NaN;
        const age = Date.now() - time;
        if (!Number.isFinite(time) || age < -5000) {
          setView({ ...quote, quality: 'unknown', eventTime: null });
        } else if (quote.quality === 'current') {
          const stale = () => setView({ ...quote, quality: 'stale' });
          if (age >= 60_000) stale();
          else {
            setView(quote);
            expiry = setTimeout(stale, 60_000 - age);
          }
        } else setView(quote);
      } catch {
        if (controller.signal.aborted) return;
        clearTimeout(expiry);
        setView('failed');
      }
      // Schedule after completion. Never overlap a slow stock-provider request.
      next = setTimeout(poll, 30_000);
    }

    function visibility() {
      pause();
      setView(undefined);
      if (!document.hidden) next = setTimeout(poll, 0);
    }
    // Defer the first fetch so a setup/cleanup cycle creates no duplicate request.
    if (!document.hidden) next = setTimeout(poll, 0);
    document.addEventListener('visibilitychange', visibility);
    return () => {
      pause();
      document.removeEventListener('visibilitychange', visibility);
    };
  }, [provider, symbol]);

  if (!view) return <span className="text-xs text-secondary-text">{text.connecting}</span>;
  if (view === 'failed') return <span className="text-xs text-danger" role="status">{text.quoteFailure}</span>;
  return (
    <div className="min-w-0 text-xs leading-5 tabular-nums" role="region" aria-label={text.quoteLabel}>
      <div className="flex flex-wrap items-baseline gap-x-2">
        <span>{text.quoteLabel}</span>
        <strong className="text-base">{price(view.price)} {view.instrument.currency}</strong>
        {view.changePct != null && view.changeWindow && <span className={tone(view.changePct)}>
          {view.changeWindow === '24h' ? '24h' : text.session} {pct(view.changePct)}
        </span>}
        {view.bid != null && view.ask != null && <span>{text.bid} {price(view.bid)} · {text.ask} {price(view.ask)}</span>}
        {view.volume != null && view.volumeWindow && <span className="text-secondary-text">
          {view.volumeWindow === '24h' ? '24h' : text.session} {text.volume} {view.instrument.kind === 'spot' ? formatQuantity(view.volume, 2) : number(view.volume, 0)}
          {' '}{view.instrument.kind === 'spot' ? 'BTC' : text.shares}
        </span>}
      </div>
      <p className="break-words text-secondary-text">
        {view.source} · {view.quality !== 'current' && <strong className="text-danger">
          {view.quality === 'stale' ? text.quoteStale : text.quoteUnknown} · </strong>}
        {view.eventTime ? utc(view.eventTime, true) : `${text.fetched} ${utc(view.fetchedAt, true)}`} UTC · {text.quoteRefresh}
      </p>
    </div>
  );
}

export function QuoteMonitor(props: Props) {
  const [tracking, setTracking] = useState(false);
  const Icon = tracking ? Pause : Activity;
  return (
    <div className="flex min-w-0 flex-wrap items-center gap-2">
      {tracking && <QuoteSnapshot {...props} />}
      <Button size="sm" variant="ghost" type="button" aria-pressed={tracking} onClick={() => setTracking(!tracking)}>
        <Icon aria-hidden size={14} /> {tracking ? props.text.quoteStop : props.text.quoteStart}
      </Button>
    </div>
  );
}
