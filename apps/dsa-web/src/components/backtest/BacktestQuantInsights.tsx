import type React from 'react';
import { useMemo, useState } from 'react';
import { Activity, ChevronDown, ChevronUp, ShieldAlert } from 'lucide-react';
import { Badge, Card } from '../common';
import { toCamelCase } from '../../api/utils';
import { formatUiText, type UiLanguage } from '../../i18n/uiText';
import { BACKTEST_QUANT_TEXT } from '../../locales/backtestQuantText';
import { Button } from '../ui/button';
import { formatPriceChange, getPnlToneClass } from '../../utils/format';
import { BacktestEquityCurve } from './BacktestEquityCurve';
import type { BacktestQuantMetrics, PerformanceMetrics } from '../../types/backtest';

const LEGACY_PRE_V1_2_ENGINES = new Set(['v1', '1', '1.0', 'v1.1', '1.1']);

function usesLegacyPerSampleCompounding(engineVersion?: string | null): boolean {
  const normalized = (engineVersion ?? '').trim().toLowerCase();
  return Boolean(normalized) && LEGACY_PRE_V1_2_ENGINES.has(normalized);
}

interface BacktestQuantInsightsProps {
  overallPerf: PerformanceMetrics | null;
  stockPerf: PerformanceMetrics | null;
  language: UiLanguage;
}

function ReturnValue({ value }: { value?: number | null }) {
  return <span className={getPnlToneClass(value)}>{formatPriceChange(value)}</span>;
}

function QuantMetric({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="min-w-0 rounded-lg bg-muted/65 px-2.5 py-2">
      <dt className="text-xs text-muted-foreground">{label}</dt>
      <dd className="mt-1 text-base font-semibold tabular-nums leading-tight [overflow-wrap:anywhere]">{children}</dd>
    </div>
  );
}

function fmtUnsignedPct(value: number | null | undefined, decimals = 2): string {
  if (value == null || !Number.isFinite(value)) return '--';
  return `${value.toFixed(decimals)}%`;
}

function fmtRatio(value: number | null | undefined, decimals = 2): string {
  if (value == null || !Number.isFinite(value)) return '--';
  return value.toFixed(decimals);
}

interface ParsedAdviceRow {
  advice: string;
  total: number;
  win: number;
  loss: number;
  neutral: number;
  winRatePct: number | null;
}

function parseAdviceBreakdown(raw: Record<string, unknown> | undefined): ParsedAdviceRow[] {
  if (!raw || typeof raw !== 'object') return [];
  const rows: ParsedAdviceRow[] = [];
  for (const [advice, bucket] of Object.entries(raw)) {
    if (!bucket || typeof bucket !== 'object') continue;
    const item = bucket as Record<string, unknown>;
    const total = Number(item.total || 0);
    if (!Number.isFinite(total) || total <= 0) continue;
    const win = Number(item.win || 0);
    const loss = Number(item.loss || 0);
    const neutral = Number(item.neutral || 0);
    const wrRaw = item.win_rate_pct ?? item.winRatePct;
    const winRatePct = typeof wrRaw === 'number' && Number.isFinite(wrRaw) ? wrRaw : null;
    rows.push({ advice, total, win, loss, neutral, winRatePct });
  }
  return rows.sort((a, b) => b.total - a.total || a.advice.localeCompare(b.advice)).slice(0, 6);
}

export const BacktestQuantInsights: React.FC<BacktestQuantInsightsProps> = ({
  overallPerf,
  stockPerf,
  language,
}) => {
  const [collapsed, setCollapsed] = useState(false);
  const qt = BACKTEST_QUANT_TEXT[language];
  const activePerf = stockPerf ?? overallPerf;

  const quant: BacktestQuantMetrics | null = useMemo(() => {
    if (!activePerf) return null;
    if (activePerf.quantMetrics && typeof activePerf.quantMetrics === 'object') {
      return activePerf.quantMetrics;
    }
    const diag = activePerf.diagnostics as Record<string, unknown> | undefined;
    const rawDiag = diag?.quantMetrics ?? diag?.quant_metrics;
    if (rawDiag && typeof rawDiag === 'object') {
      return toCamelCase<BacktestQuantMetrics>(rawDiag);
    }
    return null;
  }, [activePerf]);

  const adviceRows = useMemo(
    () => parseAdviceBreakdown(activePerf?.adviceBreakdown),
    [activePerf?.adviceBreakdown],
  );

  if (!activePerf) return null;

  const hasQuantSamples = Boolean(quant && (quant.sampleCount ?? 0) > 0);
  const hasRenderableCurve =
    (quant?.equityCurve?.length ?? 0) >= 2 &&
    (quant?.equityCurve ?? []).every((pt) => typeof pt.equityPct === 'number' && Number.isFinite(pt.equityPct));
  const exitEntries = Object.entries(quant?.exitReasonBreakdown ?? {}).filter(([, count]) => count > 0);
  const scopeLabel = stockPerf?.code ? `${qt.stockScopePrefix}: ${stockPerf.code}` : qt.overallScope;
  const sampleMethodNote = usesLegacyPerSampleCompounding(activePerf.engineVersion)
    ? qt.legacySampleMethod
    : qt.sampleMethod;
  const profitFactorDisplay = !quant
    ? '--'
    : quant.profitFactor != null
      ? fmtRatio(quant.profitFactor)
      : quant.avgWinPct != null && quant.avgLossPct == null
        ? '∞'
        : '--';

  return (
    <Card padding="sm" className="@container/quant">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <Activity className="h-4 w-4 text-primary" />
          <span className="text-sm font-semibold text-foreground">
            {qt.panelTitle}
          </span>
          <Badge variant="info">{scopeLabel}</Badge>
          {hasQuantSamples && (
            <span className="text-xs tabular-nums text-muted-foreground">
              {qt.sampleTrades}:{' '}
              {formatUiText(qt.tradesCountUnit, {
                count: quant?.sampleCount ?? 0,
                active: quant?.activeTradeCount ?? 0,
              })}
            </span>
          )}
        </div>
        <Button
          type="button"
          variant="outline"
          size="xs"
          onClick={() => setCollapsed((prev) => !prev)}
          aria-expanded={!collapsed}
          className="gap-1"
        >
          {collapsed ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronUp className="h-3.5 w-3.5" />}
          {collapsed ? qt.expandPanel : qt.collapsePanel}
        </Button>
      </div>

      {!collapsed && (
        <div className="mt-3 space-y-3">
          {hasQuantSamples && quant ? (
            <>
              <dl className="grid grid-cols-2 gap-2 @md/quant:grid-cols-3 @3xl/quant:grid-cols-6">
                <QuantMetric label={qt.cumulativeReturn}><ReturnValue value={quant.cumulativeReturnPct} /></QuantMetric>
                <QuantMetric label={qt.profitFactor}>{profitFactorDisplay}</QuantMetric>
                <QuantMetric label={qt.expectancyPerTrade}><ReturnValue value={quant.expectancyPct} /></QuantMetric>
                <QuantMetric label={qt.sharpeAndSortino}>
                  {fmtRatio(quant.sharpeRatio)} / {fmtRatio(quant.sortinoRatio)}
                </QuantMetric>
                <QuantMetric label={qt.maxDrawdownAndCalmar}>
                  <span className="text-warning">{fmtUnsignedPct(quant.maxDrawdownPct)}</span>
                  <span className="text-muted-text"> / </span>
                  <span>{fmtRatio(quant.calmarRatio)}</span>
                </QuantMetric>
                <QuantMetric label={qt.payoffRatio}>{fmtRatio(quant.payoffRatio)}</QuantMetric>
              </dl>

              <div className={hasRenderableCurve ? 'grid items-center gap-4 @2xl/quant:grid-cols-[minmax(0,1fr)_minmax(14rem,34%)]' : ''}>
                {hasRenderableCurve && <BacktestEquityCurve points={quant.equityCurve ?? []} language={language} />}
                <div className="flex flex-col gap-2 text-xs">
                  <dl className="divide-y divide-border tabular-nums">
                    <div className="flex flex-wrap items-center justify-between gap-2 py-2">
                      <dt className="text-muted-foreground">{qt.avgWinLoss}</dt>
                      <dd className="font-semibold"><ReturnValue value={quant.avgWinPct} /> / <ReturnValue value={quant.avgLossPct} /></dd>
                    </div>
                    <div className="flex flex-wrap items-center justify-between gap-2 py-2">
                      <dt className="text-muted-foreground">{qt.bestWorstTrade}</dt>
                      <dd className="font-semibold"><ReturnValue value={quant.bestTradePct} /> / <ReturnValue value={quant.worstTradePct} /></dd>
                    </div>
                    <div className="flex flex-wrap items-center justify-between gap-2 py-2">
                      <dt className="text-muted-foreground">{qt.streakRecord}</dt>
                      <dd className="font-semibold">
                        {quant.maxConsecutiveWins != null && quant.maxConsecutiveLosses != null
                          ? formatUiText(qt.streakUnit, { wins: quant.maxConsecutiveWins, losses: quant.maxConsecutiveLosses })
                          : '--'}
                      </dd>
                    </div>
                  </dl>
                  {exitEntries.length > 0 && (
                    <div className="border-t border-border pt-2">
                      <div className="mb-1 text-[11px] text-muted-text">{qt.exitBreakdownTitle}</div>
                      <div className="flex flex-wrap gap-1.5">
                        {exitEntries.map(([reason, count]) => (
                          <span
                            key={reason}
                            className="inline-flex items-center gap-1 rounded-lg border border-border bg-background/40 px-2 py-0.5 text-[11px] text-secondary-text"
                          >
                            <span>{qt.exitReasons[reason] ?? reason}</span>
                            <span className="font-mono font-semibold text-foreground">{count}</span>
                          </span>
                        ))}
                      </div>
                    </div>
                  )}
                </div>
              </div>
              <p className="border-t border-border pt-2 text-xs leading-relaxed text-muted-foreground">{sampleMethodNote}</p>
            </>
          ) : (
            <div className="flex items-center gap-2 rounded-xl border border-dashed border-border bg-surface-elevated/30 px-3 py-2 text-xs text-muted-text">
              <ShieldAlert className="h-4 w-4 flex-shrink-0 text-warning" />
              <span>{qt.legacyMetricsHint}</span>
            </div>
          )}

          {adviceRows.length > 0 && (
            <div className="rounded-xl border border-border bg-surface-elevated/35 p-2.5">
              <div className="mb-2 text-[11px] font-medium text-muted-text">{qt.adviceBreakdownTitle}</div>
              <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 xl:grid-cols-3">
                {adviceRows.map((row) => (
                  <div
                    key={row.advice}
                    className="flex items-center justify-between gap-2 rounded-lg border border-border bg-background/35 px-2.5 py-1.5 text-xs"
                  >
                    <span className="truncate font-medium text-foreground">
                      {qt.adviceLabels[row.advice] ?? row.advice}
                    </span>
                    <div className="flex items-center gap-2 font-mono">
                      <span className="text-primary">
                        {row.winRatePct != null ? `${row.winRatePct.toFixed(1)}%` : '--'}
                      </span>
                      <span className="text-[11px] text-muted-text">
                        {row.win}/{row.loss}/{row.neutral}
                      </span>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      )}
    </Card>
  );
};
