import { useEffect, useId, useRef, useState } from 'react';
import { CandlestickChart, ChartNoAxesCombined } from 'lucide-react';
import type { QuantStudy } from '../../../types/quant';
import type { LabText } from '../../../locales/quantLab';
import { formatQuantity, number, pct, price, tone, utc } from './format';

const color = 'hsl(var(--primary))';
const faint = 'hsl(var(--border))';
const secondary = 'hsl(var(--secondary-text))';
const top = 12;
const bottom = 215;
const fastColor = 'hsl(var(--primary))';
const slowColor = 'hsl(var(--color-warning))';
const h = 278;

export function StudyChart({ study, text }: { study: QuantStudy; text: LabText }) {
  const [mode, setMode] = useState<'price' | 'curve'>('price');
  const [cursor, setCursor] = useState<number>();
  const [width, setWidth] = useState(740);
  const box = useRef<HTMLDivElement>(null);
  const fill = useId();
  useEffect(() => {
    const el = box.current;
    if (!el || typeof ResizeObserver === 'undefined') return;
    const resize = new ResizeObserver(() => setWidth(Math.max(250, Math.round(el.clientWidth))));
    resize.observe(el);
    return () => resize.disconnect();
  }, []);

  const { history, curve, holdoutStart } = study;
  const candles = mode === 'price';
  const bars = history.bars.slice(-Math.max(24, Math.floor((width - 80) / 7)));
  const points = candles ? bars : curve;
  const dates = candles ? bars.map(b => b.end) : curve.map(p => p.time);
  const average = (window: number) => {
    const sums = [0];
    for (const bar of history.bars) sums.push(sums[sums.length - 1] + bar.close);
    return bars.map((_, i) => {
      const end = history.bars.length - bars.length + i + 1;
      return end < window ? null : (sums[end] - sums[end - window]) / window;
    });
  };
  const fast = average(study.plan.fast);
  const slow = average(study.plan.slow);
  const values = candles
    ? [...bars.flatMap(b => [b.low, b.high]), ...fast.concat(slow).filter(v => v !== null)]
    : curve.flatMap(p => [p.equity, p.benchmark]);
  const low = Math.min(...values);
  const high = Math.max(...values);
  const range = Math.max(high - low, Math.abs(low) * 0.0001, 1e-9);
  const step = (width - 80) / points.length;
  const x = (i: number) => 4 + (i + 0.5) * step;
  const y = (n: number) => top + (high - n) * (bottom - top) / range;
  const volume = Math.max(1e-9, ...bars.map(b => b.volume ?? 0));
  const index = Math.min(cursor ?? points.length - 1, points.length - 1);
  const bar = bars[index];
  const point = curve[index];
  const hold = dates.findIndex(d => Date.parse(d) >= Date.parse(holdoutStart));
  const labelCount = Math.max(2, Math.floor((width - 80) / 114));
  const line = (key: 'equity' | 'benchmark') => curve.map((p, i) => `${i ? 'L' : 'M'}${x(i)} ${y(p[key])}`).join(' ');
  const rows = candles ? [
    [text.open, price(bar.open)], [text.high, price(bar.high)], [text.low, price(bar.low)],
    [text.closed, price(bar.close)],
    [text.volume, history.instrument.kind === 'spot' ? formatQuantity(bar.volume, 3) : number(bar.volume, 0)],
  ] : [
    [text.curve, number(point.equity)], [text.benchmark, number(point.benchmark)], [text.currentDrawdown, pct(point.drawdownPct)],
  ];

  return (
    <div className="min-w-0">
      <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
        <div className="inline-flex gap-1 rounded-lg border border-border bg-muted/60 p-0.5">
          {(['price', 'curve'] as const).map(key => {
            const Icon = key === 'price' ? CandlestickChart : ChartNoAxesCombined;
            return (
              <button type="button" key={key} aria-pressed={mode === key} onClick={() => { setMode(key); setCursor(undefined); }}
                className="inline-flex h-8 items-center gap-1.5 rounded-md px-3 text-xs font-medium text-secondary-text hover:text-primary aria-pressed:bg-card aria-pressed:text-primary aria-pressed:shadow-sm">
                <Icon size={15} />{text[key]}
              </button>
            );
          })}
        </div>
        <span className="text-xs tabular-nums text-secondary-text">{utc(dates[index])} UTC</span>
      </div>
      <dl className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs tabular-nums">
        {rows.map(([key, value]) => <div className="flex items-center gap-1.5" key={key}>
          {!candles && <span className={key === text.curve ? 'w-4 border-t-2 border-primary' : key === text.benchmark ? 'w-4 border-t-2 border-dashed border-secondary-text' : ''} />}
          <dt className="text-secondary-text">{key}</dt>
          <dd className={candles && key === text.closed ? tone(bar.close - bar.open) : 'font-medium'}>{value}</dd>
        </div>)}
        {candles && [fast, slow].map((data, i) => <div className="flex items-center gap-1.5" key={i}>
          <span className="w-4 border-t-2" style={{ borderColor: i ? slowColor : fastColor }} />
          <dt className="text-secondary-text">MA{i ? study.plan.slow : study.plan.fast}</dt>
          <dd className="font-medium">{data[index] == null ? '—' : price(data[index])}</dd>
        </div>)}
      </dl>
      <div ref={box} className="mt-2 w-full">
        <svg viewBox={`0 0 ${width} ${h}`} width="100%" height={h} role="slider" tabIndex={0}
          aria-label={`${text[mode]} · ${text.closeChart}`} aria-valuemin={1} aria-valuemax={points.length}
          aria-valuenow={index + 1} aria-valuetext={`${utc(dates[index])} UTC · ${rows.map(r => r.join(' ')).join(' · ')}`}
          className="touch-pan-y cursor-crosshair overflow-visible rounded-md focus-visible:outline-2 focus-visible:outline-primary"
          onPointerMove={e => setCursor(Math.max(0, Math.min(points.length - 1, Math.floor((e.clientX - e.currentTarget.getBoundingClientRect().left - 4) / step))))}
          onPointerLeave={() => setCursor(undefined)}
          onKeyDown={e => {
            if (['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(e.key)) {
              e.preventDefault();
              const next = e.key === 'Home' ? 0 : e.key === 'End' ? points.length - 1 : index + (e.key === 'ArrowLeft' ? -1 : 1);
              setCursor(Math.max(0, Math.min(points.length - 1, next)));
            }
          }}>
          <defs><linearGradient id={fill} x1="0" y1="0" x2="0" y2="1">
            <stop offset="0" stopColor={color} stopOpacity={0.16} /><stop offset="1" stopColor={color} stopOpacity={0} />
          </linearGradient></defs>
          {Array.from({ length: 5 }, (_, i) => {
            const value = high - range * i / 4;
            return <g key={i}>
              <line x1={4} x2={width - 76} y1={y(value)} y2={y(value)} stroke={faint} strokeDasharray="3 4" />
              <text x={width - 1} y={y(value) + 4} fontSize={11} textAnchor="end" fill={secondary} className="tabular-nums">
                {value >= 1e6 ? number(value / 1e6, 2) + 'M' : price(value)}
              </text>
            </g>;
          })}
          {candles ? bars.map((b, i) => {
            const paint = b.close >= b.open ? 'var(--home-price-up)' : 'var(--home-price-down)';
            const volumeHeight = 26 * (b.volume ?? 0) / volume;
            return <g key={b.start} stroke={paint} fill={paint}>
              <path d={`M${x(i)} ${y(b.high)} V${y(b.low)}`} />
              <rect x={x(i) - step * 0.31} y={y(Math.max(b.open, b.close))} width={step * 0.62}
                height={Math.max(1, Math.abs(y(b.close) - y(b.open)))} stroke="none" />
              <rect x={x(i) - step * 0.31} y={250 - volumeHeight} width={step * 0.62} height={volumeHeight} stroke="none" opacity={0.55} />
            </g>;
          }) : <>
            {hold > 0 && <line x1={x(hold)} x2={x(hold)} y1={top} y2={bottom} stroke={color} strokeDasharray="2 3" />}
            {hold > 0 && <text x={Math.min(width - 76, x(hold) + 24)} y={242} textAnchor="end" fontSize={11} fill={color}>{text.holdoutShort}</text>}
            <path d={`${line('equity')} L${x(points.length - 1)} ${bottom} L${x(0)} ${bottom} Z`} fill={`url(#${fill})`} />
            <path d={line('benchmark')} stroke={secondary} strokeWidth={1.5} strokeDasharray="5 4" fill="none" />
            <path d={line('equity')} stroke={color} strokeWidth={2.1} strokeLinejoin="round" fill="none" />
          </>}
          {candles && [fast, slow].map((data, i) => (
            <polyline key={i} points={data.map((n, j) => n == null ? '' : `${x(j)},${y(n)}`).join(' ')}
              stroke={i ? slowColor : fastColor} strokeWidth={1.4} fill="none" strokeLinejoin="round" />
          ))}
          {Array.from({ length: labelCount }, (_, i) => {
            const pos = Math.round(i * (points.length - 1) / (labelCount - 1));
            return <text key={i} x={x(pos)} y={270} fill={secondary} fontSize={11}
              textAnchor={i === 0 ? 'start' : i === labelCount - 1 ? 'end' : 'middle'}>
              {utc(dates[pos]).slice(5, history.interval === '1d' ? 10 : 16)}
            </text>;
          })}
          <line x1={x(index)} x2={x(index)} y1={top} y2={bottom} stroke={secondary} strokeDasharray="2 4" />
          <circle cx={x(index)} cy={y(candles ? bar.close : point.equity)} r="3.5" stroke="hsl(var(--card))" fill={color} />
        </svg>
      </div>
    </div>
  );
}
