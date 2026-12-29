import { useEffect, useRef, useState } from 'react';
import { Download, Play, RefreshCw, Upload } from 'lucide-react';
import { quantApi } from '../../../api/quant';
import type { LabText } from '../../../locales/quantLab';
import type { TickReport, TickSample } from '../../../types/quant';
import { Button, Input } from '../../common';
import { formatQuantity, number, pct, price, tone, utc } from './format';
import { FillTable } from './FillTable';
import { downloadSample, readTicks } from './sample';

interface Props {
  text: LabText;
  symbol: string;
  source: string;
  limit: number;
}

interface Snapshot {
  sample: TickSample;
  report: TickReport;
  seconds: boolean;
  stale: boolean;
}

function ReplayStats({ data, text }: { data: Snapshot; text: LabText }) {
  const { report: { metrics: m, latest, fills }, sample: { plan } } = data;
  const known = m.buyVolume + m.sellVolume;
  const total = known + m.unknownVolume;
  const fill = fills.at(-1);
  return (
    <section aria-label={text.tickData} className="space-y-3 border-t border-border pt-3 tabular-nums">
      <div className="flex flex-wrap justify-between gap-1 text-xs text-secondary-text">
        <span>{text.tickData} · {utc(m.start, true)} → {utc(m.end, true)} UTC</span>
        <span>{plan.latency_ms} ms · {text.fee} {plan.costs.fee_bps} bp · {text.slippage} {plan.costs.slippage_bps} bp</span>
      </div>
      {data.stale && <p className="text-xs text-danger">{text.stale}</p>}
      {data.seconds && <p className="text-xs text-secondary-text">{text.wholeSecond}</p>}
      <dl className="grid grid-cols-2 gap-3 sm:grid-cols-4 xl:grid-cols-8">
        {[
          [text.tickReturn, pct(m.netReturnPct), m.netReturnPct],
          [text.drawdown, pct(m.maxDrawdownPct), m.maxDrawdownPct],
          [text.equity, number(latest.equity)],
          [text.fees, number(m.fees)],
          [text.slip, number(m.slippage)],
          [text.fills, number(fills.length, 0)],
          [text.count, number(latest.stats.accepted, 0)],
          [text.gaps, number(latest.stats.gaps, 0)],
        ].map(([key, value, delta]) => (
          <div key={key}>
            <dt className="mb-1 text-xs text-muted-text">{key}</dt>
            <dd className={`text-sm font-semibold ${tone(typeof delta === 'number' ? delta : null)}`}>{value}</dd>
          </div>
        ))}
      </dl>
      <div className="flex flex-wrap items-start justify-between gap-3 text-xs text-secondary-text">
        <div className="w-full max-w-md space-y-1.5">
          <div className="flex flex-wrap justify-between gap-1">
            <span>{text.buy} {formatQuantity(m.buyVolume)} BTC</span>
            <span>{text.sell} {formatQuantity(m.sellVolume)} BTC</span>
          </div>
          <div aria-hidden="true" className="flex h-1 overflow-hidden rounded-full bg-border">
            <span className="bg-current text-price-up" style={{ width: `${100 * m.buyVolume / total}%` }} />
            <span className="bg-current text-price-down" style={{ width: `${100 * m.sellVolume / total}%` }} />
          </div>
          <span className="block">{text.quotedTicks} {m.quotedTicks}/{latest.stats.accepted} · {text.filters} {latest.stats.late + latest.stats.duplicate}</span>
        </div>
        <span>{fill ? `${text.lastFill} · ${utc(fill.time, true)} UTC · ${text[fill.side]} ${formatQuantity(fill.quantity)} @ ${price(fill.price)}` : text.noTrades}</span>
      </div>
      {fills.length > 0 && (
        <details>
          <summary className="cursor-pointer text-xs text-primary">{text.tickDetails}</summary>
          <div className="mt-3"><FillTable fills={fills} text={text} /></div>
        </details>
      )}
    </section>
  );
}

export function TickPlayback({ text, symbol, source, limit }: Props) {
  const [data, setData] = useState<Snapshot>();
  const [delay, setDelay] = useState('100');
  const [fee, setFee] = useState('10');
  const [slip, setSlip] = useState('5');
  const [status, setStatus] = useState<'idle' | 'loading' | 'error'>('idle');
  const upload = useRef<HTMLInputElement>(null);
  const pending = useRef<AbortController | null>(null);
  useEffect(() => () => pending.current?.abort(), []);
  const loading = status === 'loading';

  async function run(file?: File, refresh = false) {
    pending.current?.abort();
    const request = new AbortController();
    pending.current = request;
    setStatus('loading');
    try {
      let seconds = data?.seconds ?? source === 'bitstamp';
      let stale = data?.stale ?? false;
      let sample: TickSample;
      if (file) {
        sample = await readTicks(file, symbol, source);
        seconds = source === 'bitstamp';
        stale = false;
      } else {
        let ticks = data?.sample.ticks;
        if (!ticks || refresh) {
          const next = await quantApi.trades(symbol, source, limit, request.signal);
          ticks = next.ticks;
          seconds = next.resolution === 's';
          stale = next.quality !== 'current';
        }
        sample = { ticks, plan: { latency_ms: Number(delay), costs: {
          allocation_pct: 20, fee_bps: Number(fee), slippage_bps: Number(slip),
        } } };
      }
      if (request.signal.aborted) return;
      const report = await quantApi.replayTicks(sample, request.signal);
      if (request.signal.aborted) return;
      setDelay(String(sample.plan.latency_ms));
      setFee(String(sample.plan.costs.fee_bps));
      setSlip(String(sample.plan.costs.slippage_bps));
      setData({ report, sample, seconds, stale });
      setStatus('idle');
    } catch {
      if (!request.signal.aborted) setStatus('error');
    }
  }

  return (
    <div className="mt-3 space-y-3">
      <form onSubmit={e => { e.preventDefault(); void run(); }}>
        <fieldset className="flex flex-wrap items-end gap-2" disabled={loading}>
          <div className="grid w-full min-w-0 grid-cols-2 gap-2 sm:grid-cols-3 xl:max-w-lg [&>div]:min-w-0 [&>div:first-child]:col-span-2 sm:[&>div:first-child]:col-span-1">
            <Input type="number" required min={1} max={10000} label={text.delay} value={delay} onChange={e => setDelay(e.target.value)} />
            <Input type="number" required min={0} max={500} step="any" label={text.feeBps} value={fee} onChange={e => setFee(e.target.value)} />
            <Input type="number" required min={0} max={500} step="any" label={text.slippageBps} value={slip} onChange={e => setSlip(e.target.value)} />
          </div>
          <Button type="submit" size="sm" isLoading={loading} loadingText={text.running}>
            <Play size={14} />{data ? text.tickRerun : `${text.fetchTicks} · ${limit}`}
          </Button>
          {data && <Button type="button" size="sm" variant="secondary" onClick={e => {
            if (e.currentTarget.form?.reportValidity()) void run(undefined, true);
          }}><RefreshCw size={14} />{text.fetchTicks}</Button>}
          <Button type="button" size="sm" variant="secondary" onClick={() => upload.current?.click()}>
            <Upload size={14} />{text.tickImport}
          </Button>
          {data && status === 'idle' && (
            <Button type="button" size="sm" variant="secondary" onClick={() => downloadSample(data.sample)}>
              <Download size={14} />{text.tickExport}
            </Button>
          )}
          <input ref={upload} aria-label={text.tickImport} type="file" hidden accept=".json,application/json" onChange={e => {
            const file = e.target.files?.[0];
            e.target.value = '';
            if (file) void run(file);
          }} />
        </fieldset>
      </form>
      <p className="text-xs leading-5 text-secondary-text">{text.tickInfo}</p>
      {status === 'error' && <p role="alert" className="text-sm text-danger">{text.tickError}</p>}
      {data && status === 'idle' && <ReplayStats data={data} text={text} />}
    </div>
  );
}
