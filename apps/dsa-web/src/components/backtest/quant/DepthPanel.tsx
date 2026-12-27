import { useEffect, useRef, useState } from 'react';
import { Layers3, RefreshCw } from 'lucide-react';
import { quantApi } from '../../../api/quant';
import type { LabText } from '../../../locales/quantLab';
import type { DepthView, PriceLevel, Sweep } from '../../../types/quant';
import { Button, Card, Input } from '../../common';
import { number, pct, price, tone, utc } from './format';

interface Props { text: LabText; symbol: string; source: string }

function size(value: number) {
  return number(value, value > 0 && value < 0.0001 ? 8 : 4);
}

function QuantityCell({ level, scale, bid }: { level?: PriceLevel; scale: number; bid: boolean }) {
  if (!level) return <td>—</td>;
  return (
    <td className="relative px-1.5 py-1">
      <span aria-hidden className={`absolute inset-y-0.5 bg-current opacity-15 ${bid ? 'right-0 text-price-up' : 'left-0 text-price-down'}`}
        style={{ width: `${level.size / scale * 100}%` }} />
      {size(level.size)}
    </td>
  );
}

function SweepSummary({ value, label, text }: { value: Sweep; label: string; text: LabText }) {
  return (
    <div>
      <dt className="text-xs text-secondary-text">{label}</dt>
      <dd className="mt-1 font-semibold tabular-nums">{value.complete ? price(value.averagePrice!) : '—'}</dd>
      <dd className="mt-1 text-xs text-secondary-text">
        {value.complete ? `${text.impact} ${number(value.impactBps, 3)} bp` :
          `${text.unfilled} ${size(value.unfilled)} BTC`}
      </dd>
    </div>
  );
}

function Ladder({ view, text }: { view: DepthView; text: LabText }) {
  const { book } = view;
  const maximum = Math.max(...[...book.bids, ...book.asks].map(row => row.size));
  const bidShare = (view.imbalance + 1) * 50;
  return (
    <div className="min-w-0">
      <div aria-hidden className="mb-2 flex h-1 gap-1 overflow-hidden rounded-full">
        <span className="bg-current text-price-up" style={{ width: `${bidShare}%` }} />
        <span className="flex-1 bg-current text-price-down" />
      </div>
      <table className="w-full text-right text-xs tabular-nums sm:text-sm [&_th]:px-1.5 [&_th]:py-1.5 [&_th]:font-medium [&_th]:text-secondary-text">
        <caption className="sr-only">{book.source} · {text.book}</caption>
        <thead><tr><th>{text.bidSize}</th><th>{text.bid}</th><th>{text.ask}</th><th>{text.askSize}</th></tr></thead>
        <tbody>
          {Array.from({ length: Math.max(book.bids.length, book.asks.length) }, (_, index) => {
            const bid = book.bids[index];
            const ask = book.asks[index];
            return (
              <tr key={index} className="hover:bg-muted/60">
                <QuantityCell level={bid} scale={maximum} bid />
                <td className="border-r border-border px-1.5 text-price-up">{bid ? price(bid.price) : '—'}</td>
                <td className="px-1.5 text-price-down">{ask ? price(ask.price) : '—'}</td>
                <QuantityCell level={ask} scale={maximum} bid={false} />
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

export function DepthPanel({ text, source, symbol }: Props) {
  const [quantity, setQuantity] = useState('0.1');
  const [view, setView] = useState<DepthView>();
  const [state, setState] = useState<'idle' | 'loading' | 'error' | 'expired'>('idle');
  const pending = useRef<AbortController | null>(null);
  useEffect(() => () => pending.current?.abort(), []);
  useEffect(() => {
    if (!view) return;
    const at = Date.parse(view.book.eventTime || view.book.fetchedAt);
    const expires = view.book.quality === 'stale' ? 0 : Math.min(10_000, Math.max(0, at + 10_000 - Date.now()));
    const timer = setTimeout(() => setState('expired'), expires);
    return () => clearTimeout(timer);
  }, [view]);

  async function load() {
    pending.current?.abort();
    const request = new AbortController();
    pending.current = request;
    setView(undefined);
    setState('loading');
    try {
      const data = await quantApi.depth(symbol, source, Number(quantity), request.signal);
      if (request.signal.aborted) return;
      setView(data);
      setState('idle');
    } catch {
      if (!request.signal.aborted) setState('error');
    }
  }

  return (
    <Card padding="sm" className="min-w-0">
      <form className="flex flex-wrap items-center justify-between gap-3" onSubmit={e => { e.preventDefault(); void load(); }}>
        <h3 className="flex items-center gap-2 text-sm font-semibold">
          <Layers3 size={16} />{text.book}
          <span className="text-xs font-normal text-secondary-text">{source} · {symbol}</span>
        </h3>
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <div className="w-28">
            <Input aria-label={`${text.quantity} BTC`} type="number" min="0.00000001" step="any" max="1000000"
              value={quantity} required disabled={state === 'loading'}
              onChange={e => { setQuantity(e.target.value); setView(undefined); setState('idle'); }} />
          </div>
          <span className="text-secondary-text">BTC</span>
          <Button type="submit" size="sm" variant="secondary" isLoading={state === 'loading'} loadingText={text.running}>
            <RefreshCw size={13} />{view ? text.refreshBook : text.readBook}
          </Button>
        </div>
      </form>
      {state === 'error' && <p className="mt-3 text-sm text-danger" role="alert">{text.bookFailed}</p>}
      {view && (
        <div className="mt-3 grid min-w-0 gap-5 border-t border-border pt-4 lg:grid-cols-[minmax(310px,1.1fr)_1fr]">
          <div className="overflow-x-auto"><Ladder view={view} text={text} /></div>
          <div>
            <dl className="grid grid-cols-2 gap-x-3 gap-y-4 text-sm tabular-nums">
              <div><dt className="text-xs text-secondary-text">{text.spread}</dt>
                <dd className="mt-1 font-semibold">{number(view.spread)} · {number(view.spreadBps, 3)} bp</dd></div>
              <div><dt className="text-xs text-secondary-text">{text.mid}</dt>
                <dd className="mt-1 font-semibold">{price(view.mid)} USD</dd></div>
              <div><dt className="text-xs text-secondary-text">{text.imbalance}</dt>
                <dd className={`mt-1 font-semibold ${tone(view.imbalance)}`}>{pct(view.imbalance * 100)}</dd></div>
              <div><dt className="text-xs text-secondary-text">{text.quantity}</dt>
                <dd className="mt-1 font-semibold">{size(view.quantity)} BTC</dd></div>
              <SweepSummary label={text.buySweep} value={view.buy} text={text} />
              <SweepSummary label={text.sellSweep} value={view.sell} text={text} />
            </dl>
            <p className="mt-4 border-t border-border pt-3 text-xs leading-5 text-secondary-text">
              {view.book.eventTime ? `${text.bookTime} · ${utc(view.book.eventTime, true)} UTC` : text.timeUnknown}<br />
              {text.fetched} · {utc(view.book.fetchedAt, true)} UTC
            </p>
            {state === 'expired' && <p role="status" className="mt-2 text-xs text-danger">{text.oldBook}</p>}
          </div>
        </div>
      )}
      <p className="mt-2 text-xs leading-5 text-secondary-text">{text.bookHint}</p>
    </Card>
  );
}
