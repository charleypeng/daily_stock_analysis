import { useState } from 'react';
import { ArrowRight, Check, CircleAlert } from 'lucide-react';
import type { LabText } from '../../../locales/quantLab';
import type { QuantStudy, Strategy } from '../../../types/quant';
import { Button, Card, Tooltip } from '../../common';
import { number, pct, price, tone, utc } from './format';
import { DepthPanel } from './DepthPanel';
import { ResultTable } from './ResultTable';
import { MarketHeadlines } from './MarketHeadlines';
import { MarketTape } from './MarketTape';
import { StudyChart } from './StudyChart';

interface Props {
  study: QuantStudy;
  text: LabText;
  switchStrategy: (strategy: Strategy) => void;
  canStream: boolean;
  canInspectDepth: boolean;
  imported: boolean;
}

function Metric({ title, value, delta }: { title: string; value: string; delta?: number }) {
  return <div className="min-w-0">
    <dt className="mb-1 text-xs text-secondary-text">{title}</dt>
    <dd className={`text-lg font-semibold tracking-tight tabular-nums ${tone(delta)}`}>{value}</dd>
  </div>;
}

const tableStyle = 'w-full text-right text-sm tabular-nums whitespace-nowrap [&_th]:font-medium [&_th]:text-xs [&_th]:text-secondary-text [&_tr]:border-b [&_tr]:border-border/70 [&_td]:px-3 [&_th]:px-3 [&_td]:py-2.5 [&_th]:py-2 [&_td:first-child]:text-left [&_th:first-child]:text-left';

function FillTable({ study, text }: Pick<Props, 'study' | 'text'>) {
  const [all, setAll] = useState(false);
  const rows = [...study.fills].reverse();
  return (
    <Card padding="sm" className="min-w-0">
      <div className="mb-2 flex items-center justify-between gap-3">
        <h3 className="text-sm font-semibold">{text.fills} · {rows.length}</h3>
        {rows.length > 6 && <Button size="sm" variant="ghost" onClick={() => setAll(!all)}>{all ? text.less : text.more}</Button>}
      </div>
      {!rows.length ? <p className="py-2 text-sm text-muted-text">{text.noTrades}</p> : (
        <div className="max-h-96 overflow-auto" tabIndex={0} role="region" aria-label={text.fills}>
          <ResultTable label={text.fills}
            labels={[`${text.time} · UTC`, text.quantity, text.fillPrice, text.fees, text.realized, text.reason]}
            rows={rows.slice(0, all ? undefined : 6).map((fill, i) => ({
              id: `${fill.time}-${i}`,
              cells: [
                `${utc(fill.time)} UTC`,
                <span className={tone(fill.side === 'buy' ? 1 : -1)}>{text[fill.side]} {number(fill.quantity, 5)}</span>,
                price(fill.price), number(fill.fee),
                <span className={tone(fill.realizedPnl)}>{number(fill.realizedPnl)}</span>,
                <span>{fill.reason === 'drawdown' ? text.drawdownStop : text[fill.reason]} {fill.timing === 'intrabar' && <span className="text-xs text-muted-text">{text.intrabar}</span>}</span>,
              ],
            }))} />
        </div>
      )}
    </Card>
  );
}

export function StudyResults({ study, text, switchStrategy, canStream, canInspectDepth, imported }: Props) {
  const { plan, latest, history, results } = study;
  const current = results.find(r => r.strategy === plan.strategy)!;
  const { full, holdout } = current;
  const { symbol, currency } = history.instrument;
  const factors = latest.factors;
  return (
    <section className="grid min-w-0 grid-cols-1 gap-4" aria-label={text.result}>
      <Card padding="sm" className="min-w-0">
        <div className="mb-4 flex flex-wrap items-start justify-between gap-3">
          <div>
            <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
              <h2 className="text-xl font-semibold tracking-tight">{symbol}</h2>
              <strong className="text-xl font-semibold tracking-tight tabular-nums">{price(factors.close)}</strong>
              <span className="text-xs text-secondary-text">{currency} · {text.closed}</span>
            </div>
            <p className="mt-1 text-xs text-secondary-text">
              {history.source} · {history.interval} · {history.bars.length} {text.barsUnit} · {utc(latest.asOf)} UTC
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <span className="rounded-md bg-muted px-2.5 py-1.5 text-xs font-medium">{text[plan.strategy]}</span>
            <span className="rounded-md border border-primary/25 bg-primary/5 px-2.5 py-1.5 text-xs font-medium text-primary">{imported ? text.sampleTarget : text.target} · {text[latest.target]}</span>
          </div>
        </div>
        {history.fallbackFrom.length > 0 && <p className="mb-3 text-xs text-secondary-text">{text.sourceChange} {history.fallbackFrom.join(' / ')}</p>}
        {latest.reason !== 'signal' && <p className="mb-3 flex items-center gap-2 text-sm text-danger" role="status">
          <CircleAlert size={14} />{latest.reason === 'drawdown' ? text.drawdownStop : text[latest.reason]}
        </p>}
        <dl className="mb-4 grid grid-cols-2 gap-x-4 gap-y-3 border-y border-border py-3 sm:grid-cols-3 xl:grid-cols-6">
          <Metric title={text.full} value={pct(full.netReturnPct)} delta={full.netReturnPct} />
          <Metric title={text.holdout} value={pct(holdout.netReturnPct)} delta={holdout.netReturnPct} />
          <Metric title={text.drawdown} value={pct(full.maxDrawdownPct)} delta={full.maxDrawdownPct} />
          <Metric title={text.benchmark} value={pct(full.benchmarkReturnPct)} delta={full.benchmarkReturnPct} />
          <Metric title={text.excess} value={pct(full.excessPct)} delta={full.excessPct} />
          <Metric title={text.sharpe} value={number(full.sharpe)} />
        </dl>
        <div className="grid min-w-0 gap-5 xl:grid-cols-[minmax(0,1fr)_260px]">
          <StudyChart study={study} text={text} />
          <aside className="flex min-w-0 flex-col gap-3 border-t border-border pt-3 xl:border-t-0 xl:border-l xl:pt-0 xl:pl-5">
            <div>
              <h3 className="text-sm font-semibold">{text.active} · {text[latest.activeStrategy]}</h3>
              <p className="mt-1.5 text-xs leading-5 text-secondary-text">{text.method[plan.strategy]}</p>
            </div>
            <dl className="grid grid-cols-1 gap-x-5 gap-y-2.5 text-xs sm:grid-cols-2 xl:grid-cols-1">
              {[
                [`MA ${plan.fast}`, price(factors.fastMa)], [`MA ${plan.slow}`, price(factors.slowMa)],
                [text.momentumPct, pct(factors.momentumPct)], ['ATR 14', price(factors.atr14)],
                [text.fees, number(full.fees)], [text.slip, number(full.slippage)],
              ].map(([key, value]) => <div className="flex items-center justify-between gap-2" key={key}>
                <dt className="text-secondary-text">{key}</dt><dd className="font-medium tabular-nums">{value}</dd>
              </div>)}
            </dl>
            {!imported && <MarketHeadlines text={text} symbol={symbol} />}
          </aside>
        </div>
      </Card>
      {canStream && <MarketTape text={text} symbol={symbol} source={history.source} />}
      {canInspectDepth && <DepthPanel text={text} symbol={symbol} source={history.source} />}
      <Card padding="sm" className="min-w-0">
        <div className="mb-3 flex flex-wrap items-baseline justify-between gap-2">
          <h3 className="text-sm font-semibold">{text.compare}</h3>
          <span className="text-xs text-secondary-text">{text.holdoutShort} · {utc(study.holdoutStart)} UTC</span>
        </div>
        <div className="overflow-x-auto" tabIndex={0} role="region" aria-label={text.compare}>
          <ResultTable label={text.compare}
            labels={[text.strategy, text.full, text.holdout, text.excess, text.drawdown, text.sharpe, 'Sortino', text.closeCount, text.winRate]}
            rows={results.map(r => ({
              id: r.strategy,
              active: r.strategy === plan.strategy,
              cells: [
                <Tooltip content={r.strategy === plan.strategy ? text.method[r.strategy] : text.change}>
                  <button type="button" className="inline-flex items-center gap-2 font-medium text-primary hover:underline disabled:no-underline"
                    disabled={r.strategy === plan.strategy} onClick={() => switchStrategy(r.strategy)}>
                    {text[r.strategy]}{r.strategy === plan.strategy ? <Check size={14} /> : <ArrowRight size={13} />}
                  </button>
                </Tooltip>,
                <span className={tone(r.full.netReturnPct)}>{pct(r.full.netReturnPct)}</span>,
                <span className={tone(r.holdout.netReturnPct)}>{pct(r.holdout.netReturnPct)}</span>,
                <span className={tone(r.full.excessPct)}>{pct(r.full.excessPct)}</span>,
                <span className={tone(r.full.maxDrawdownPct)}>{pct(r.full.maxDrawdownPct)}</span>,
                number(r.full.sharpe), number(r.full.sortino), r.full.closedTrades,
                r.full.winRatePct == null ? '—' : `${number(r.full.winRatePct, 1)}%`,
              ],
            }))} />
        </div>
        <p className="mt-3 text-xs leading-5 text-secondary-text">{text.historyHint}</p>
        <details className="mt-2 text-xs">
          <summary className="cursor-pointer font-medium text-primary">{text.folds} · {study.folds.length}</summary>
          <div className="mt-2 max-h-60 overflow-auto">
            <table className={tableStyle}>
              <thead><tr><th>{text.strategy}</th><th>{text.train} UTC</th><th>{text.test} UTC</th></tr></thead>
              <tbody>{study.folds.map(fold => <tr key={fold.trainedThrough}>
                <td>{text[fold.strategy]}</td><td>{utc(fold.trainedThrough)}</td>
                <td>{fold.testStart && fold.testEnd ? `${utc(fold.testStart)} → ${utc(fold.testEnd)}` : text.pending}</td>
              </tr>)}</tbody>
            </table>
          </div>
        </details>
      </Card>
      <FillTable study={study} text={text} />
      <p className="text-xs leading-5 text-secondary-text">{text.risk}</p>
    </section>
  );
}
