import { useEffect, useRef, useState } from 'react';
import { History, Radio, Square } from 'lucide-react';
import { quantApi } from '../../../api/quant';
import { toCamelCase } from '../../../api/utils';
import type { LabText } from '../../../locales/quantLab';
import type { LiveTick, PaperFill } from '../../../types/quant';
import { Button, Card } from '../../common';
import { TickPlayback } from './TickPlayback';
import { formatQuantity, number, pct, price, tone, utc } from './format';

interface Props {
  symbol: string;
  source: string;
  tradeLimit: number;
  canStream: boolean;
  text: LabText;
}
type Status = 'connecting' | 'online' | 'reconnecting' | 'offline' | 'delayed';

export function MarketTape({ symbol, source, text, canStream, tradeLimit }: Props) {
  const [history, setHistory] = useState(!canStream);
  const [status, setStatus] = useState<Status>('offline');
  const [view, setView] = useState<LiveTick>();
  const [lastFill, setLastFill] = useState<PaperFill>();
  const stream = useRef<EventSource | null>(null);
  const lastReceived = useRef(0);

  useEffect(() => () => {
    stream.current?.close();
    stream.current = null;
  }, []);

  function disconnect() {
    stream.current?.close();
    stream.current = null;
    setStatus('offline');
    setView(undefined);
    setLastFill(undefined);
  }

  function connect() {
    if (stream.current) return;
    const es = quantApi.stream(symbol, source);
    stream.current = es;
    setStatus('connecting');
    es.addEventListener('tick', e => {
      if (stream.current !== es) return;
      const next = toCamelCase<LiveTick>(JSON.parse((e as MessageEvent).data));
      lastReceived.current = Date.now();
      setStatus('online');
      setView(next);
      if (next.fill) setLastFill(next.fill);
    });
    es.addEventListener('reconnecting', () => {
      if (stream.current !== es) return;
      setView(undefined);
      setLastFill(undefined);
      setStatus('reconnecting');
    });
    es.addEventListener('filtered', () => {
      if (stream.current === es && Date.now() - lastReceived.current >= 10_000) setStatus('delayed');
    });
    es.addEventListener('heartbeat', () => {
      if (stream.current === es && Date.now() - lastReceived.current >= 10_000) setStatus('delayed');
    });
    const close = () => { if (stream.current === es) disconnect(); };
    es.addEventListener('end', close);
    es.onerror = close;
  }

  return (
    <Card padding="sm" className="min-w-0 scroll-mt-16">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <Radio size={16} className={status === 'online' ? 'text-primary' : 'text-muted-text'} />
          <h3 className="text-sm font-semibold">{text.live}</h3>
          <span className="text-xs text-secondary-text">{source} · {symbol}</span>
          {!history && <span role="status" aria-label={text.liveStatus} className="text-xs font-medium text-primary">{text[status]}</span>}
        </div>
        <div className="flex flex-wrap gap-2">
          {tradeLimit > 0 && canStream && status === 'offline' && (
            <Button size="sm" variant="secondary" aria-expanded={history} onClick={() => setHistory(!history)}>
              <History size={14} />{history ? text.exitSample : text.tickPlayback}
            </Button>
          )}
          {!history && canStream && (
            <Button size="sm" variant="secondary" onClick={status === 'offline' ? connect : disconnect}>
              {status === 'offline' ? <Radio size={14} /> : <Square size={12} />}
              {status === 'offline' ? text.start : text.disconnect}
            </Button>
          )}
        </div>
      </div>
      {view && status === 'online' && <dl className="my-3 grid grid-cols-2 gap-3 border-y border-border py-3 tabular-nums sm:grid-cols-4 xl:grid-cols-8">
        {[
          [text.last, price(view.tick.price), view.returnBps],
          [text.flow, pct(view.imbalance === null ? null : view.imbalance * 100), view.imbalance],
          [text.vwap, price(view.vwap)], [text.signal, text[view.signal]], [text.equity, number(view.equity)],
          [text.count, number(view.stats.accepted, 0)],
          [text.filters, number(view.stats.late + view.stats.stale + view.stats.duplicate, 0)],
          [text.lag, `${number(view.lagMs, 0)} ms`],
        ].map(([key, value, delta]) => <div key={key}>
          <dt className="mb-1 text-xs text-muted-text">{key}</dt>
          <dd className={`text-sm font-semibold ${tone(typeof delta === 'number' ? delta : null)}`}>{value}</dd>
        </div>)}
      </dl>}
      {view && status === 'online' && <div className="mb-2 flex flex-wrap gap-x-5 text-xs tabular-nums text-secondary-text">
        <span>{utc(view.tick.eventTime, true)} UTC · {formatQuantity(view.tick.size)} BTC</span>
        {lastFill && <span>{text.lastFill} · {text[lastFill.side]} {formatQuantity(lastFill.quantity)} @ {price(lastFill.price)}</span>}
      </div>}
      {history ? <TickPlayback text={text} symbol={symbol} source={source} limit={tradeLimit} />
        : <p className="mt-2 text-xs leading-5 text-secondary-text">{text.liveHint}</p>}
    </Card>
  );
}
