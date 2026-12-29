import { useMemo, useState } from 'react';
import { TrendingUp } from 'lucide-react';
import type { UiLanguage } from '../../i18n/uiText';
import { BACKTEST_QUANT_TEXT } from '../../locales/backtestQuantText';
import type { BacktestEquityPoint } from '../../types/backtest';
import { formatPriceChange, getPnlToneClass } from '../../utils/format';

interface BacktestEquityCurveProps {
  points: BacktestEquityPoint[];
  language: UiLanguage;
}

export function BacktestEquityCurve({ points, language }: BacktestEquityCurveProps) {
  const [cursor, setCursor] = useState<{ points: BacktestEquityPoint[]; index: number } | null>(null);
  const qt = BACKTEST_QUANT_TEXT[language];
  const chartData = useMemo(() => {
    if (points.length < 2) return null;
    const firstIndex = points[0]?.index != null ? Number(points[0].index) : null;
    const lastIndex = points[points.length - 1]?.index != null
      ? Number(points[points.length - 1].index)
      : null;
    const startsAtOrigin = firstIndex == null || firstIndex <= 1;
    const numericValues: number[] = [];
    for (const pt of points) {
      if (typeof pt.equityPct !== 'number' || !Number.isFinite(pt.equityPct)) {
        return null;
      }
      numericValues.push(pt.equityPct);
    }
    const values = startsAtOrigin ? [0, ...numericValues] : numericValues;
    const minVal = Math.min(...values);
    const maxVal = Math.max(...values);
    const span = maxVal === minVal ? 1 : maxVal - minVal;
    const pad = span * 0.14;
    const low = minVal - pad;
    const high = maxVal + pad;
    const range = high - low;
    if (!Number.isFinite(range) || range <= 0) return null;

    const width = 360;
    const height = 84;
    const xPad = 8;
    const yPad = 8;
    const innerW = width - xPad * 2;
    const innerH = height - yPad * 2;

    const coords = values.map((v, idx) => {
      const x = xPad + (idx / Math.max(1, values.length - 1)) * innerW;
      const y = yPad + ((high - v) / range) * innerH;
      return { x: Number(x.toFixed(1)), y: Number(y.toFixed(1)), v };
    });

    const rawZeroY = yPad + ((high - 0) / range) * innerH;
    const showZeroLine = low <= 0 && high >= 0;
    const zeroY = Number(rawZeroY.toFixed(1));
    const baselineY = Number(Math.min(height - yPad, Math.max(yPad, rawZeroY)).toFixed(1));
    const polyPoints = coords.map((c) => `${c.x},${c.y}`).join(' ');
    const areaPath = [
      `M ${coords[0].x},${baselineY}`,
      ...coords.map((c) => `L ${c.x},${c.y}`),
      `L ${coords[coords.length - 1].x},${baselineY}`,
      'Z',
    ].join(' ');

    return {
      width,
      height,
      xPad,
      innerW,
      zeroY,
      showZeroLine,
      startsAtOrigin,
      firstIndex,
      lastIndex,
      polyPoints,
      areaPath,
      coords,
      bounds: (minVal === maxVal ? [minVal] : [maxVal, minVal]).map(value => ({
        value,
        top: (yPad + (high - value) / range * innerH) / height * 100,
      })),
      firstDate: points[0]?.date || '',
      lastDate: points[points.length - 1]?.date || '',
    };
  }, [points]);

  if (!chartData) return null;

  // The plotted origin is synthetic. The cursor visits only real observations.
  const dataOffset = chartData.startsAtOrigin ? 1 : 0;
  const inspecting = cursor?.points === points && cursor.index < points.length;
  const index = inspecting ? cursor.index : points.length - 1;
  const point = points[index];
  const coord = chartData.coords[index + dataOffset];
  const stamp = point.date || `#${point.index}`;
  const selected = formatPriceChange(coord.v);
  const reset = () => setCursor(null);
  const minX = chartData.coords[dataOffset].x;
  const maxX = chartData.width - chartData.xPad;

  return (
    <div className="min-w-0">
      <div className="mb-1 flex flex-wrap items-center justify-between gap-x-2 gap-y-1 text-xs">
        <span className="flex items-center gap-1.5 font-medium text-secondary-text">
          <TrendingUp className="size-3.5 text-primary" aria-hidden="true" />
          {qt.equityCurveTitle}
        </span>
        <span className={`font-semibold tabular-nums ${getPnlToneClass(coord.v)}`}>
          {inspecting ? stamp : qt.equityCurveLatest} · {selected}
        </span>
      </div>
      <div className="relative ml-14 h-28 rounded-sm focus-within:ring-2 focus-within:ring-ring">
        {chartData.bounds.map(({ value, top }) => (
          <div key={value} aria-hidden="true" className="absolute inset-x-0 border-t border-dashed border-border/70" style={{ top: `${top}%` }}>
            <span className="absolute right-full -translate-y-1/2 whitespace-nowrap pr-1 text-[11px] tabular-nums text-muted-foreground">
              {Number(value.toPrecision(4))}%
            </span>
          </div>
        ))}
        <svg
          viewBox={`0 0 ${chartData.width} ${chartData.height}`}
          preserveAspectRatio="none"
          className="absolute inset-0 size-full text-primary"
          role="img"
          aria-label={qt.equityCurveTitle}
        >
          {chartData.showZeroLine && (
            <line
              x1={chartData.xPad}
              x2={chartData.width - chartData.xPad}
              y1={chartData.zeroY}
              y2={chartData.zeroY}
              stroke="hsl(var(--muted-foreground))"
              strokeDasharray="3 3"
              strokeWidth={0.7}
              vectorEffect="non-scaling-stroke"
            />
          )}
          <path d={chartData.areaPath} fill="currentColor" fillOpacity={0.09} />
          <polyline
            fill="none"
            stroke="currentColor"
            strokeWidth={2}
            strokeLinejoin="round"
            strokeLinecap="round"
            vectorEffect="non-scaling-stroke"
            points={chartData.polyPoints}
          />
        </svg>
        <div
          aria-hidden="true"
          className={`pointer-events-none absolute inset-y-0 w-px ${inspecting ? 'bg-primary/50' : ''}`}
          style={{ left: `${coord.x / chartData.width * 100}%` }}
        >
          <div
            className="absolute size-2.5 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 border-card bg-primary"
            style={{ top: `${coord.y / chartData.height * 100}%` }}
          />
        </div>
        <input
          type="range"
          min={0}
          max={points.length - 1}
          value={index}
          aria-label={qt.inspectEquity}
          aria-valuetext={`${stamp} · ${selected}`}
          className="absolute inset-y-0 h-full cursor-crosshair opacity-0"
          style={{ left: `${minX / chartData.width * 100}%`, width: `${(maxX - minX) / chartData.width * 100}%` }}
          onChange={event => setCursor({ points, index: event.currentTarget.valueAsNumber })}
          onPointerMove={event => {
            if (event.pointerType !== 'mouse' || event.buttons) return;
            const rect = event.currentTarget.getBoundingClientRect();
            const x = minX + (event.clientX - rect.left) / rect.width * (maxX - minX);
            const nearest = Math.round((x - chartData.xPad) / chartData.innerW * (chartData.coords.length - 1));
            const sample = Math.max(0, Math.min(points.length - 1, nearest - dataOffset));
            if (!inspecting || sample !== index) setCursor({ points, index: sample });
          }}
          onPointerLeave={event => { if (event.pointerType === 'mouse') reset(); }}
          onBlur={reset}
          onKeyDown={event => { if (event.key === 'Escape') reset(); }}
        />
      </div>
      <div className="mt-1 flex flex-wrap items-center justify-between gap-x-2 text-[11px] tabular-nums text-muted-foreground">
        <span>
          {!chartData.startsAtOrigin && chartData.firstIndex != null
            ? (chartData.firstDate ? `#${chartData.firstIndex} · ${chartData.firstDate}` : `#${chartData.firstIndex}`)
            : (chartData.firstDate || qt.equityCurveStart)}
        </span>
        {!chartData.startsAtOrigin && chartData.firstIndex != null && (
          <span className="order-last w-full text-center">
            {qt.equityCurveWindowHint
              .replace('{count}', String(points.length))
              .replace('{start}', String(chartData.firstIndex))}
          </span>
        )}
        <span>
          {!chartData.startsAtOrigin && chartData.lastIndex != null
            ? (chartData.lastDate ? `#${chartData.lastIndex} · ${chartData.lastDate}` : `#${chartData.lastIndex}`)
            : chartData.lastDate}
        </span>
      </div>
    </div>
  );
}
