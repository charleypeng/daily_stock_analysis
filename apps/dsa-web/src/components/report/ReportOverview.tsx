import { Clock3, ClipboardCheck, Star, TrendingUp } from 'lucide-react';
import type React from 'react';
import type {
  ReportDetails as ReportDetailsType,
  ReportMeta,
  ReportSummary as ReportSummaryType,
} from '../../types/analysis';
import { Badge, Button, Card, ScoreGauge } from '../common';
import { cn } from '../../utils/cn';
import { getDecisionActionTone } from '../../utils/decisionAction';
import { formatDateTime, formatPriceChange, getPnlToneClass } from '../../utils/format';
import { getMarketPhaseSummaryLabel, getPartialBarLabel } from '../../utils/marketPhase';
import {
  getCandlestickRows,
  getReportText,
  normalizeReportLanguage,
} from '../../utils/reportLanguage';
import { useUiLanguage } from '../../contexts/UiLanguageContext';
import { ReportQuote } from './ReportQuote';
import { ShareImageButton } from './ShareImageButton';

interface ReportOverviewProps {
  meta: ReportMeta;
  summary: ReportSummaryType;
  details?: ReportDetailsType;
  isHistory?: boolean;
  watchlist?: {
    isInWatchlist: (code: string) => boolean;
    onToggle: (code: string) => void;
    isActioning: boolean;
    actionMessage: string | null;
  };
}

type BoardStatus = 'leading' | 'lagging';

type BoardSignal = {
  status: BoardStatus;
  changePct?: number;
};

type BoardSignalMaps = {
  sectors: Map<string, BoardSignal>;
  concepts: Map<string, BoardSignal>;
};

type PreparedBoard = {
  key: string;
  name: string;
  signal?: BoardSignal;
};

const normalizeBoardName = (value?: string): string =>
  (value || '').trim().replace(/\s+/g, ' ');

const normalizeBoardType = (value?: string): 'sector' | 'concept' | null => {
  const normalized = (value || '').trim().toLowerCase();
  if (!normalized) {
    return null;
  }
  if (['行业', '行业板块', 'industry', 'sector'].includes(normalized)) {
    return 'sector';
  }
  if (['概念', '概念板块', '题材', 'concept', 'theme'].includes(normalized)) {
    return 'concept';
  }
  return null;
};

const coerceFiniteNumber = (value: unknown): number | undefined => {
  if (typeof value === 'number') {
    return Number.isFinite(value) ? value : undefined;
  }
  if (typeof value === 'string') {
    const trimmed = value.trim().replace(/%$/, '');
    if (!trimmed) {
      return undefined;
    }
    const parsed = Number(trimmed);
    return Number.isFinite(parsed) ? parsed : undefined;
  }
  return undefined;
};

const buildRankingSignalMap = (rankings?: ReportDetailsType['sectorRankings']): Map<string, BoardSignal> => {
  const signalMap = new Map<string, BoardSignal>();
  const topBoards = Array.isArray(rankings?.top) ? rankings.top : [];
  const bottomBoards = Array.isArray(rankings?.bottom) ? rankings.bottom : [];

  topBoards.forEach((item) => {
    const normalizedName = normalizeBoardName(item?.name);
    const changePct = coerceFiniteNumber(item?.changePct);
    if (!normalizedName || changePct === undefined) {
      return;
    }
    signalMap.set(normalizedName, {
      status: 'leading',
      changePct,
    });
  });

  bottomBoards.forEach((item) => {
    const normalizedName = normalizeBoardName(item?.name);
    const changePct = coerceFiniteNumber(item?.changePct);
    if (!normalizedName || changePct === undefined) {
      return;
    }
    signalMap.set(normalizedName, {
      status: 'lagging',
      changePct,
    });
  });

  return signalMap;
};

const buildBoardSignalMaps = (details?: ReportDetailsType): BoardSignalMaps => ({
  sectors: buildRankingSignalMap(details?.sectorRankings),
  concepts: buildRankingSignalMap(details?.conceptRankings),
});

const resolveBoardSignal = (
  board: { name?: string; type?: string },
  signalMaps: BoardSignalMaps,
): BoardSignal | undefined => {
  const boardName = normalizeBoardName(board.name);
  if (!boardName) {
    return undefined;
  }
  const boardType = normalizeBoardType(board.type);
  if (boardType === 'sector') {
    return signalMaps.sectors.get(boardName);
  }
  if (boardType === 'concept') {
    return signalMaps.concepts.get(boardName);
  }
  const sectorSignal = signalMaps.sectors.get(boardName);
  const conceptSignal = signalMaps.concepts.get(boardName);
  if (sectorSignal && !conceptSignal) {
    return sectorSignal;
  }
  if (conceptSignal && !sectorSignal) {
    return conceptSignal;
  }
  return undefined;
};

const buildPreparedRelatedBoards = (
  boards: ReportDetailsType['belongBoards'],
  signalMaps: BoardSignalMaps,
): PreparedBoard[] => {
  if (!Array.isArray(boards)) {
    return [];
  }

  return boards.reduce<PreparedBoard[]>((preparedBoards, board, index) => {
    const boardName = normalizeBoardName(board?.name);
    if (!boardName) {
      return preparedBoards;
    }
    preparedBoards.push({
      key: `${boardName}-${board?.code || index}`,
      name: boardName,
      signal: resolveBoardSignal(board, signalMaps),
    });
    return preparedBoards;
  }, []);
};

/**
 * 报告概览区组件 - 终端风格
 */
export const ReportOverview: React.FC<ReportOverviewProps> = ({
  meta,
  summary,
  details,
  watchlist,
}) => {
  const { t } = useUiLanguage();
  const reportLanguage = normalizeReportLanguage(meta.reportLanguage);
  const text = getReportText(reportLanguage);
  const patternRows = getCandlestickRows(
    details?.candlestickPatterns,
    reportLanguage,
  );
  const marketPhaseLabel = getMarketPhaseSummaryLabel(meta.marketPhaseSummary, reportLanguage);
  const partialBarLabel = meta.marketPhaseSummary?.isPartialBar === true
    ? getPartialBarLabel(reportLanguage)
    : null;
  const relatedBoards = (Array.isArray(details?.belongBoards) ? details.belongBoards : [])
    .filter((board) => normalizeBoardName(board?.name).length > 0);
  const boardSignals = buildBoardSignalMaps(details);
  const preparedRelatedBoards = buildPreparedRelatedBoards(relatedBoards, boardSignals);

  const getBoardStatusLabel = (status: BoardStatus): string => {
    if (status === 'leading') {
      return text.leadingBoard;
    }
    return text.laggingBoard;
  };

  const getBoardStatusVariant = (status: BoardStatus): 'success' | 'danger' => {
    if (status === 'leading') {
      return 'success';
    }
    return 'danger';
  };

  const renderBoardChip = (board: PreparedBoard) => (
    <div
      key={board.key}
      className="inline-flex shrink-0 items-center gap-2 text-sm"
    >
      <span className="rounded-md bg-muted px-2 py-1 text-xs font-medium text-secondary-text">
        {board.name}
      </span>
      {board.signal && (
        <Badge
          variant={getBoardStatusVariant(board.signal.status)}
          className="home-board-status-badge shadow-none"
        >
          {getBoardStatusLabel(board.signal.status)}
        </Badge>
      )}
      {board.signal && board.signal.changePct !== undefined && board.signal.changePct !== null && (
        <span className={cn('text-xs tabular-nums', getPnlToneClass(board.signal.changePct))}>
          {formatPriceChange(board.signal.changePct)}
        </span>
      )}
    </div>
  );

  const allowWatchlist = watchlist && meta.reportType !== 'market_review' && meta.assetType !== 'index';
  const isWatching = allowWatchlist && watchlist.isInWatchlist(meta.stockCode);
  const actionLabel = summary.actionLabel?.trim();
  return (
    <Card padding="none" className="home-report-hero @container text-left">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border px-4 py-[var(--report-padding)] @xl:px-5">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="break-words text-xl font-semibold leading-tight tracking-tight text-foreground @xl:text-[22px]">
              {meta.stockName || meta.stockCode}
            </h2>
            {meta.stockName && meta.stockName !== meta.stockCode && (
              <span className="rounded-md bg-muted px-1.5 py-0.5 font-mono text-xs text-secondary-text">{meta.stockCode}</span>
            )}
          </div>
          <div className="mt-1.5 flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
            <span className="inline-flex items-center gap-1 tabular-nums">
              <Clock3 className="size-3.5" aria-hidden="true" />
              {formatDateTime(meta.createdAt)}
            </span>
            {marketPhaseLabel && <Badge aria-label={marketPhaseLabel}>{marketPhaseLabel}</Badge>}
            {partialBarLabel && <Badge variant="warning" aria-label={partialBarLabel}>{partialBarLabel}</Badge>}
          </div>
        </div>
        <div className="flex shrink-0 items-center gap-2">
          {allowWatchlist && (
            <Button
              variant="secondary"
              size="sm"
              aria-label={isWatching ? t('report.removeFromWatchlist') : t('report.addToWatchlist')}
              aria-pressed={Boolean(isWatching)}
              isLoading={watchlist.isActioning}
              onClick={() => watchlist.onToggle(meta.stockCode)}
              className="h-8 gap-1.5 px-2 text-xs"
            >
              <Star aria-hidden="true" className={isWatching ? 'size-4 fill-current text-warning' : 'size-4'} />
              <span className="@max-md:sr-only">{t('report.watchlist')}</span>
            </Button>
          )}
          <ShareImageButton
            recordId={meta.id}
            reportTitle={`${meta.stockName || meta.stockCode}-${meta.stockCode}`}
            reportLanguage={reportLanguage}
            className="@max-md:[&>span]:sr-only"
          />
        </div>
        {allowWatchlist && watchlist.actionMessage && (
          <p className="w-full text-right text-xs text-secondary-text" role="status">{watchlist.actionMessage}</p>
        )}
      </div>

      <div className="px-4 py-[var(--report-gap)] @xl:px-5">
        <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-4 @lg:flex-nowrap @xl:gap-x-5">
          <ReportQuote {...meta} />
          <div className="order-last min-w-0 basis-full @lg:order-none @lg:flex-1 @lg:not-first:border-l @lg:not-first:border-border @lg:not-first:pl-3 @xl:not-first:pl-5">
            <h3 className="mb-1.5 text-xs font-medium text-muted-foreground">{text.keyInsights}</h3>
            <p className="whitespace-pre-wrap text-pretty text-[15px] font-medium leading-6 text-foreground [overflow-wrap:anywhere]">
              {summary.analysisSummary || text.noAnalysisSummary}
            </p>
          </div>
          <div className="max-w-28 shrink-0 text-center @xl:max-w-40">
            <h3 className="sr-only">{text.marketSentiment}</h3>
            <ScoreGauge score={summary.sentimentScore} language={reportLanguage} />
          </div>
        </div>

        <div className="mt-[var(--report-gap)] grid gap-3 rounded-lg bg-muted/65 px-3 py-[var(--report-padding)] @min-[28rem]:grid-cols-2 @lg:gap-5 @lg:px-4">
          <div className="min-w-0">
            <h4 className="flex flex-wrap items-center gap-1.5 text-xs font-medium text-muted-foreground">
              <ClipboardCheck className="size-4 text-primary" aria-hidden="true" />
              <span>{text.actionAdvice}</span>
              {actionLabel && actionLabel !== summary.operationAdvice && (
                <Badge variant={getDecisionActionTone(summary.action, actionLabel)}>{actionLabel}</Badge>
              )}
            </h4>
            <p className="mt-1 text-sm font-medium leading-6 [overflow-wrap:anywhere]">{summary.operationAdvice || text.noAdvice}</p>
          </div>
          <div className="min-w-0 border-t border-border pt-3 @min-[28rem]:border-l @min-[28rem]:border-t-0 @min-[28rem]:pl-3 @min-[28rem]:pt-0 @lg:pl-5">
            <h4 className="flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
              <TrendingUp className="size-4 text-primary" aria-hidden="true" />
              {text.trendPrediction}
            </h4>
            <p className="mt-1 text-sm font-medium leading-6 [overflow-wrap:anywhere]">{summary.trendPrediction || text.noPrediction}</p>
          </div>
        </div>
        {patternRows.length > 0 ? (
          <div className="mt-4 border-t border-border/60 pt-3 text-left">
            <span className="label-uppercase">{text.candlestickPatterns}</span>
            <ul className="mt-1 divide-y divide-border/50">
              {patternRows.map(({ patternId, name, confirmedDate, direction, label }) => (
                <li key={patternId} className="flex items-center gap-3 py-2 text-sm">
                  <span className="min-w-0 flex-1 font-medium text-foreground">{name}</span>
                  <time dateTime={confirmedDate} className="shrink-0 text-xs tabular-nums text-muted-text">
                    {confirmedDate}
                  </time>
                  <span className={`shrink-0 whitespace-nowrap rounded-md px-2 py-1 text-xs font-medium ${
                    direction === 'bullish' ? 'bg-success/10 text-success' : 'bg-danger/10 text-danger'
                  }`}>
                    {label}
                  </span>
                </li>
              ))}
            </ul>
          </div>
        ) : null}
        {details?.emptyNewsDisclosure ? (
          <p
            role="note"
            className="mt-3 rounded-lg border border-warning/30 bg-warning/10 px-3 py-2 text-left text-sm leading-6 text-foreground"
          >
            {details.emptyNewsDisclosure}
          </p>
        ) : null}
      </div>

      {preparedRelatedBoards.length > 0 && (
        <section aria-label={text.relatedBoards} className="flex flex-col items-start gap-x-3 gap-y-1.5 @sm:flex-row @sm:items-center border-t border-border px-4 py-[var(--report-padding)] @xl:px-5">
          <h3 className="shrink-0 text-xs font-medium text-muted-foreground">{text.relatedBoards}</h3>
          <div className="home-related-board-list flex min-h-6 w-full min-w-0 max-w-full flex-nowrap items-center gap-3 overflow-x-auto overscroll-x-contain touch-pan-x">
            {preparedRelatedBoards.map(renderBoardChip)}
          </div>
        </section>
      )}
    </Card>
  );
};
