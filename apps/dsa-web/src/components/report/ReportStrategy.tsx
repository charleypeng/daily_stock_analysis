import { Component, lazy, Suspense, useEffect, useRef, useState } from 'react';
import type React from 'react';
import { LineChart } from 'lucide-react';
import { stocksApi, type StockHistoryResponse, type StockKLineItem } from '../../api/stocks';
import type { ReportLanguage, ReportStrategy as ReportStrategyType } from '../../types/analysis';
import { Card } from '../common';
import { Button } from '../ui/button';
import { PriceLevelGrid } from './PriceLevelGrid';
import { DashboardPanelHeader } from '../dashboard';
import { getReportText, normalizeReportLanguage } from '../../utils/reportLanguage';

const ReportPriceLevelsChart = lazy(() => import('./ReportPriceLevelsChart').then(
  ({ ReportPriceLevelsChart }) => ({ default: ReportPriceLevelsChart }),
));

interface ChartErrorBoundaryProps {
  children: React.ReactNode;
  fallback: React.ReactNode;
}

interface ChartErrorBoundaryState {
  hasError: boolean;
}

class ChartErrorBoundary extends Component<ChartErrorBoundaryProps, ChartErrorBoundaryState> {
  state: ChartErrorBoundaryState = { hasError: false };

  static getDerivedStateFromError(): ChartErrorBoundaryState {
    return { hasError: true };
  }

  render() {
    return this.state.hasError ? this.props.fallback : this.props.children;
  }
}

interface ReportStrategyProps {
  strategy?: ReportStrategyType;
  language?: ReportLanguage;
  recordId?: number;
  stockCode?: string;
  currentPrice?: number;
  historical?: boolean;
  reportDate?: string;
}

interface ChartState {
  key: string;
  requestSeq: number;
  open: boolean;
  loading: boolean;
  bars: StockKLineItem[] | null;
  priceAdjustment?: StockHistoryResponse['priceAdjustment'];
  ohlcSynthesized?: boolean | null;
  failed: boolean;
}

const EMPTY_STRATEGY_TOKENS = new Set(['', '-', '—', 'N/A', 'n/a', 'None', 'null']);
const ECHOED_SNIPER_LABEL_PREFIX_RE = /^(?:理想买入点|理想买入价|次优买入点|第二买入价|止损位|止损价|目标位|止盈位|止盈价|Ideal\s+Entry|Ideal\s+Buy|Secondary\s+Entry|Secondary\s+Buy|Stop\s*Loss|Take\s*Profit|Target(?:\s+Price)?|이상적\s*매수가?|2차\s*매수가?|손절가?|목표가?|익절가?)\s*[:：]\s*/iu;
const PRICE_CURRENCY_PREFIX_RE_SRC = '[¥$₩]?\\s*';
const PRICE_NUMBER_RE_SRC = '(?:\\d{1,3}(?:[,，]\\d{3})+|\\d+)(?:\\.\\d+)?';
const PRICE_UNIT_RE_SRC = '(?:元|美元|美金|港元|港币|港幣|日元|新台币|新臺幣|円|원|USD|CNY|HKD|TWD|KRW|JPY)';
const SINGLE_PRICE_RE_SRC = `${PRICE_CURRENCY_PREFIX_RE_SRC}${PRICE_NUMBER_RE_SRC}(?:\\s*${PRICE_UNIT_RE_SRC})?`;
const PRICE_RANGE_SEP_RE_SRC = '\\s*[-–—~～/]\\s*';
const PRICE_EXPR_RE_SRC = `${SINGLE_PRICE_RE_SRC}(?:${PRICE_RANGE_SEP_RE_SRC}${SINGLE_PRICE_RE_SRC})?`;
const PURE_PRICE_INNER_RE = new RegExp(`^${PRICE_EXPR_RE_SRC}$`, 'iu');
const LEADING_PRICE_RE = new RegExp(`^(${PRICE_EXPR_RE_SRC})`, 'iu');
const TRAILING_NOTE_DELIMITER_RE = /^\s*[，,;；—–]\s*(.+)$/u;

function stripEchoedSniperPrefix(raw: string, label: string): string {
  let text = raw.trim();
  const normalizedLabel = label.trim();
  if (normalizedLabel) {
    for (const sep of ['：', ':']) {
      const prefix = `${normalizedLabel}${sep}`;
      if (text.toLowerCase().startsWith(prefix.toLowerCase())) {
        text = text.slice(prefix.length).trim();
        break;
      }
    }
  }
  return text.replace(ECHOED_SNIPER_LABEL_PREFIX_RE, '').trim();
}

function splitStrategyValue(value?: string, label = ''): { primary: string; note: string | null } {
  if (!value) {
    return { primary: '', note: null };
  }
  const cleaned = stripEchoedSniperPrefix(value, label);
  if (EMPTY_STRATEGY_TOKENS.has(cleaned)) {
    return { primary: '', note: null };
  }

  const lastChar = cleaned[cleaned.length - 1];
  if (lastChar === ')' || lastChar === '）') {
    let depth = 0;
    let openIdx = -1;
    for (let i = cleaned.length - 1; i >= 0; i -= 1) {
      const ch = cleaned[i];
      if (ch === ')' || ch === '）') {
        depth += 1;
      } else if (ch === '(' || ch === '（') {
        depth -= 1;
        if (depth === 0) {
          openIdx = i;
          break;
        }
      }
    }
    if (openIdx > 0) {
      const head = cleaned.slice(0, openIdx).trim();
      const inner = cleaned.slice(openIdx + 1, cleaned.length - 1).trim();
      if (head && inner && !EMPTY_STRATEGY_TOKENS.has(inner)) {
        if (!/\d/.test(head) && PURE_PRICE_INNER_RE.test(inner)) {
          return { primary: inner, note: head };
        }
        if (/\d/.test(head) && !/[()（）]/.test(head)) {
          return { primary: head, note: inner };
        }
      }
    }
  }

  const leadingPrice = LEADING_PRICE_RE.exec(cleaned);
  if (leadingPrice) {
    const primary = leadingPrice[1].trim();
    const rest = cleaned.slice(leadingPrice[0].length);
    const trailing = TRAILING_NOTE_DELIMITER_RE.exec(rest);
    if (primary && trailing) {
      const note = trailing[1].trim();
      if (note && !PURE_PRICE_INNER_RE.test(note)) {
        return { primary, note };
      }
    }
  }

  return { primary: cleaned, note: null };
}

/**
 * 策略点位区组件 - 终端风格
 */
export const ReportStrategy: React.FC<ReportStrategyProps> = ({
  strategy,
  language = 'zh',
  recordId,
  stockCode,
  currentPrice,
  historical = false,
  reportDate,
}) => {
  const symbol = stockCode?.trim();
  const reportKey = `${recordId ?? 0}:${symbol?.toUpperCase() ?? ''}`;
  const activeReportKeyRef = useRef(reportKey);
  const requestSeqRef = useRef(0);
  const [activeRequestSeq, setActiveRequestSeq] = useState(0);
  useEffect(() => {
    if (activeReportKeyRef.current !== reportKey) {
      activeReportKeyRef.current = reportKey;
      requestSeqRef.current += 1;
      setActiveRequestSeq(requestSeqRef.current);
    }
  }, [reportKey]);
  const [chartState, setChartState] = useState<ChartState>({
    key: '',
    requestSeq: 0,
    open: false,
    loading: false,
    bars: null,
    priceAdjustment: null,
    ohlcSynthesized: null,
    failed: false,
  });

  if (!strategy) {
    return null;
  }

  const reportLanguage = normalizeReportLanguage(language);
  const text = getReportText(reportLanguage);
  const canShowChart = Boolean(recordId && recordId > 0 && symbol);

  const isSameReport = chartState.key === reportKey && chartState.requestSeq === activeRequestSeq;
  const showChart = isSameReport ? chartState.open : false;
  const isLoadingChart = isSameReport ? chartState.loading : false;
  const chartBars = isSameReport ? chartState.bars : null;
  const chartPriceAdjustment = isSameReport ? chartState.priceAdjustment : null;
  const chartOhlcSynthesized = isSameReport ? chartState.ohlcSynthesized : null;
  const chartFailed = isSameReport && chartState.failed;

  const fetchChartBars = async () => {
    if (!symbol || !canShowChart || isLoadingChart) {
      return;
    }
    const requestSeq = requestSeqRef.current + 1;
    requestSeqRef.current = requestSeq;
    setActiveRequestSeq(requestSeq);
    const pendingState: ChartState = {
      key: reportKey,
      requestSeq,
      open: true,
      loading: true,
      bars: null,
      priceAdjustment: null,
      ohlcSynthesized: null,
      failed: false,
    };
    setChartState(pendingState);
    try {
      const res = await stocksApi.getHistory(symbol, 180, 'daily');
      setChartState(current => activeReportKeyRef.current === reportKey
        && requestSeqRef.current === requestSeq
        && current.requestSeq === requestSeq
        ? {
            ...pendingState,
            loading: false,
            bars: res.data,
            priceAdjustment: res.priceAdjustment ?? null,
            ohlcSynthesized: res.ohlcSynthesized ?? null,
          }
        : current);
    } catch {
      setChartState(current => activeReportKeyRef.current === reportKey
        && requestSeqRef.current === requestSeq
        && current.requestSeq === requestSeq
        ? { ...pendingState, loading: false, failed: true }
        : current);
    }
  };

  const handleToggleChart = () => {
    if (showChart || chartBars?.length) {
      setChartState({ ...chartState, open: !showChart });
      return;
    }
    void fetchChartBars();
  };

  const strategyItems = [
    {
      label: text.idealBuy,
      value: strategy.idealBuy,
      tone: '--home-strategy-buy',
    },
    {
      label: text.secondaryBuy,
      value: strategy.secondaryBuy,
      tone: '--home-strategy-secondary',
    },
    {
      label: text.stopLoss,
      value: strategy.stopLoss,
      tone: '--home-strategy-stop',
    },
    {
      label: text.takeProfit,
      value: strategy.takeProfit,
      tone: '--home-strategy-take',
    },
  ].map(({ label, value, tone }) => ({ label, tone, ...splitStrategyValue(value, label) }));

  return (
    <Card padding="md" className="home-panel-card @container py-[var(--report-gap)] sm:py-[var(--report-gap)]">
      <DashboardPanelHeader
        eyebrow={text.strategyPoints}
        title={text.sniperLevels}
        actions={canShowChart ? (
          <Button
            variant="secondary"
            size="sm"
            type="button"
            onClick={handleToggleChart}
            aria-expanded={showChart}
            disabled={isLoadingChart}
            className="h-8 gap-1.5 px-2.5 text-xs"
          >
            <LineChart className="h-3.5 w-3.5 text-[hsl(var(--primary))]" />
            <span>
              {isLoadingChart
                ? text.priceLevelsChart.loading
                : text.priceLevelsChart.toggle}
            </span>
          </Button>
        ) : undefined}
        className="mb-2"
      />
      {showChart && (chartBars || chartFailed) ? (
        <ChartErrorBoundary
          key={reportKey}
          fallback={(
            <div role="alert" className="mb-3 rounded-xl border border-border/60 bg-background/40 px-3 py-4 text-center text-xs text-muted-text">
              {text.priceLevelsChart.failed}
            </div>
          )}
        >
          <Suspense fallback={<p role="status" className="mb-3 text-xs text-muted-text">{text.priceLevelsChart.loading}</p>}>
            <ReportPriceLevelsChart
              bars={chartBars ?? []}
              failed={chartFailed}
              ohlcSynthesized={chartOhlcSynthesized}
              priceAdjustment={chartPriceAdjustment}
              strategy={strategy}
              language={reportLanguage}
              reportCurrentPrice={currentPrice}
              historical={historical}
              reportDate={reportDate}
              onRetry={() => void fetchChartBars()}
            />
          </Suspense>
        </ChartErrorBoundary>
      ) : null}
      <PriceLevelGrid
        levels={strategyItems}
        reportPrice={currentPrice}
        language={reportLanguage}
      />
    </Card>
  );
};
