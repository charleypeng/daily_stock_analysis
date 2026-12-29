import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { Activity, CircleDollarSign, Cpu, Database, Gauge, RefreshCw } from 'lucide-react';
import { usageApi, type UsageDashboard, type UsageModelBreakdown, type UsageCallRecord, type UsagePeriod } from '../api/usage';
import type { ParsedApiError } from '../api/error';
import { ApiErrorAlert, AppPage, Card, EmptyState, PageHeader, StatCard } from '../components/common';
import { useUiLanguage } from '../contexts/UiLanguageContext';
import type { UiLanguage, UiTextKey, UiTextParams } from '../i18n/uiText';
import { SegmentedControl } from '../components/common/SegmentedControl';
import { WeightBar } from '../components/common/WeightBar';
import { Button } from '../components/ui/button';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '../components/ui/table';
import { isUsageTraceId, usageTracePath } from '../utils/usageTrace';

type Translate = (key: UiTextKey, params?: UiTextParams) => string;

const PERIOD_OPTIONS: UsagePeriod[] = ['today', 'month', 'all'];

const PERIOD_LABEL_KEYS: Record<UsagePeriod, UiTextKey> = {
  today: 'usage.period.today',
  month: 'usage.period.month',
  all: 'usage.period.all',
};

const CALL_TYPE_LABEL_KEYS: Record<string, UiTextKey> = {
  analysis: 'usage.callType.analysis',
  agent: 'usage.callType.agent',
  agent_analysis: 'usage.callType.agentAnalysis',
  market_review: 'usage.callType.marketReview',
  screening: 'usage.callType.screening',
  vision: 'usage.callType.vision',
};

function getLocale(language: UiLanguage): string {
  return language === 'en' ? 'en-US' : 'zh-CN';
}

function formatNumber(value: number | null | undefined, language: UiLanguage): string {
  return new Intl.NumberFormat(getLocale(language)).format(value ?? 0);
}

function formatDateTime(value: string, language: UiLanguage): string {
  if (!value) {
    return '-';
  }
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return value;
  }
  return new Intl.DateTimeFormat(getLocale(language), {
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  }).format(date);
}

function getCallTypeLabel(callType: string, t: Translate): string {
  const key = CALL_TYPE_LABEL_KEYS[callType];
  return key ? t(key) : t('usage.callType.unknown', { type: callType || '-' });
}

function buildParsedError(error: unknown, t: Translate): ParsedApiError {
  if (error && typeof error === 'object' && 'parsedError' in error) {
    const parsedError = (error as { parsedError?: ParsedApiError }).parsedError;
    if (parsedError) {
      return parsedError;
    }
  }

  const message = error instanceof Error ? error.message : t('usage.error.message');
  return {
    title: t('usage.error.title'),
    message,
    rawMessage: message,
    category: 'http_error',
  };
}

function reportedCost(value: number | null | undefined): string {
  if (value == null || !Number.isFinite(value)) return '—';
  if (value !== 0 && Math.abs(value) < 0.000001) return `USD ${value.toExponential(2)}`;
  return value.toLocaleString('en-US', {
    style: 'currency', currency: 'USD', minimumFractionDigits: 2, maximumFractionDigits: 6,
  });
}

type UsageTableProps =
  | { kind: 'model'; rows: UsageModelBreakdown[]; filtered?: never }
  | { kind: 'recent'; rows: UsageCallRecord[]; filtered: boolean };

function UsageTable({ kind, rows, filtered }: UsageTableProps) {
  const { language, t } = useUiLanguage();
  const recent = kind === 'recent';
  const title = t(recent ? 'usage.recentCalls' : 'usage.modelUsage');
  return (
    <Card padding="none" className="overflow-hidden">
      <div className="p-4">
        <h2 className="font-semibold">{title}</h2>
        <p className="mt-1 text-xs text-muted-foreground">
          {t(recent ? 'usage.recentCallsDescription' : 'usage.modelUsageDescription')}
        </p>
      </div>
      <Table aria-label={title} containerClassName="max-h-[60dvh]">
        <TableHeader className="sticky top-0 z-10">
          <TableRow>
            {recent && (
              <>
                <TableHead>{t('usage.table.time')}</TableHead>
                <TableHead>{t('usage.table.type')}</TableHead>
              </>
            )}
            <TableHead>{t('usage.table.model')}</TableHead>
            <TableHead className="text-right">Prompt</TableHead>
            <TableHead className="text-right">Completion</TableHead>
            {!recent && <TableHead className="text-right">{t('usage.maxSingleCall')}</TableHead>}
            <TableHead className="text-right">Total</TableHead>
            <TableHead className="pr-4 text-right">{t('usage.costColumn')}</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {rows.length ? rows.map(item => (
            <TableRow key={'id' in item ? item.id : item.model}>
              {'calledAt' in item && (
                <>
                  <TableCell className="text-secondary-text">{formatDateTime(item.calledAt, language)}</TableCell>
                  <TableCell>
                    <span>{getCallTypeLabel(item.callType, t)}</span>
                    {!filtered && isUsageTraceId(item.traceId) && (
                      <Link className="block text-xs underline" title={item.traceId} to={usageTracePath(item.traceId)}>
                        {t('usage.task', { id: item.traceId.slice(0, 8) })}
                      </Link>
                    )}
                    {item.stockCode && <span className="ml-2 font-mono text-xs text-muted-foreground">{item.stockCode}</span>}
                  </TableCell>
                </>
              )}
              <TableCell className="min-w-36 max-w-80 whitespace-normal [overflow-wrap:anywhere]">
                <span className="font-medium">{item.model}</span>
                {'calls' in item && (
                  <div className="mt-0.5 text-xs text-muted-foreground">{t('usage.calls', { count: formatNumber(item.calls, language) })}</div>
                )}
                {'gatewayRouteId' in item && item.gatewayRouteId && (
                  <div className="mt-0.5 text-xs text-muted-foreground">{t('usage.gatewayRoute', { id: item.gatewayRouteId })}</div>
                )}
                {'routeModel' in item && item.routeModel && item.routeModel !== item.model && (
                  <div className="mt-0.5 text-xs text-muted-foreground">{t('usage.routeModel', { model: item.routeModel })}</div>
                )}
              </TableCell>
              <TableCell className="text-right">{formatNumber(item.promptTokens, language)}</TableCell>
              <TableCell className="text-right">{formatNumber(item.completionTokens, language)}</TableCell>
              {'maxTotalTokens' in item && <TableCell className="text-right">{formatNumber(item.maxTotalTokens, language)}</TableCell>}
              <TableCell className="text-right font-semibold">{formatNumber(item.totalTokens, language)}</TableCell>
              <TableCell className="pr-4 text-right">{reportedCost(item.reportedCostUsd)}</TableCell>
            </TableRow>
          )) : (
            <TableRow>
              <TableCell colSpan={recent ? 7 : 6} className="py-8 text-center text-muted-foreground">
                {t(recent ? 'usage.noRecentCalls' : 'usage.emptyTitle')}
              </TableCell>
            </TableRow>
          )}
        </TableBody>
      </Table>
    </Card>
  );
}

const TokenUsagePage: React.FC = () => {
  const [params] = useSearchParams();
  const { t } = useUiLanguage();
  const ids = params.getAll('trace_id');
  const traceId = ids[0];
  if (ids.length && (ids.length !== 1 || !isUsageTraceId(traceId))) {
    return (
      <AppPage>
        <p role="alert">{t('usage.invalidTask')}</p>
        <Link to="/usage" className="text-sm underline">{t('usage.clearTask')}</Link>
      </AppPage>
    );
  }
  // Changing tasks must discard previous totals, even while the new request is pending.
  return <UsageView key={traceId ?? 'all'} traceId={traceId} />;
};

const UsageView: React.FC<{ traceId?: string }> = ({ traceId }) => {
  const { language, t } = useUiLanguage();
  const [period, setPeriod] = useState<UsagePeriod>(traceId ? 'all' : 'month');
  const [dashboard, setDashboard] = useState<UsageDashboard | null>(null);
  const [error, setError] = useState<ParsedApiError | null>(null);
  const [loading, setLoading] = useState(true);
  const requestSeqRef = useRef(0);

  const loadDashboard = useCallback(async () => {
    const requestSeq = requestSeqRef.current + 1;
    requestSeqRef.current = requestSeq;
    setLoading(true);
    setError(null);
    try {
      const data = await usageApi.getDashboard({ period, limit: 50, traceId });
      if (requestSeq !== requestSeqRef.current) {
        return;
      }
      setDashboard(data);
    } catch (err) {
      if (requestSeq !== requestSeqRef.current) {
        return;
      }
      setError(buildParsedError(err, t));
    } finally {
      if (requestSeq === requestSeqRef.current) {
        setLoading(false);
      }
    }
  }, [period, t, traceId]);

  useEffect(() => {
    void loadDashboard();
    return () => {
      requestSeqRef.current += 1;
    };
  }, [loadDashboard]);

  const largestCallTypeTotal = useMemo(() => {
    return Math.max(...(dashboard?.byCallType.map((item) => item.totalTokens) ?? [0]), 1);
  }, [dashboard]);

  return (
    <AppPage>
      <div className="space-y-4">
        <PageHeader
          eyebrow={t('usage.eyebrow')}
          title={t('usage.title')}
          description={t('usage.description')}
          actions={(
            <div className="flex flex-wrap items-center gap-2">
              <SegmentedControl
                options={PERIOD_OPTIONS.map(key => ({ key, label: t(PERIOD_LABEL_KEYS[key]) }))}
                label={t('usage.periodLabel')}
                value={period}
                onChange={setPeriod}
                className="border border-border"
              />
              <Button type="button" variant="outline" onClick={() => void loadDashboard()} disabled={loading}>
                <RefreshCw className={loading ? 'size-4 animate-spin' : 'size-4'} aria-hidden="true" />
                {t('usage.refresh')}
              </Button>
            </div>
          )}
        />

        {traceId && (
          <div className="flex flex-wrap items-center gap-3 text-sm">
            <span className="break-all font-mono">{t('usage.task', { id: traceId })}</span>
            <Link to="/usage" className="underline">{t('usage.clearTask')}</Link>
          </div>
        )}
        {error ? <ApiErrorAlert error={error} actionLabel={t('common.retry')} onAction={() => void loadDashboard()} /> : null}

        {loading && !dashboard ? (
          <div className="grid grid-cols-2 gap-3 xl:grid-cols-5">
            {Array.from({ length: 5 }).map((_, index) => (
              <div key={index} className="h-28 animate-pulse rounded-2xl border border-border/70 bg-card/60" />
            ))}
          </div>
        ) : null}

        {dashboard ? (
          <>
            <div className="grid grid-cols-2 gap-3 xl:grid-cols-5">
              <StatCard label={t('usage.totalTokens')} value={formatNumber(dashboard.totalTokens, language)} hint={t('usage.dateRange', { from: dashboard.fromDate, to: dashboard.toDate })} icon={<Database className="size-4" />} tone="primary" />
              <StatCard label={t('usage.totalCalls')} value={formatNumber(dashboard.totalCalls, language)} hint={t('usage.totalCallsHint')} icon={<Activity className="size-4" />} />
              <StatCard
                label={t('usage.cost')}
                value={reportedCost(dashboard.unpricedCalls ? null : dashboard.reportedCostUsd)}
                hint={dashboard.unpricedCalls
                  ? <span className="text-warning">{t('usage.unpriced', { count: formatNumber(dashboard.unpricedCalls, language) })}</span>
                  : t('usage.costHint')}
                className="col-span-2 border-primary/30 bg-primary/5 xl:col-span-1"
                icon={<CircleDollarSign className="size-4" aria-hidden="true" />}
                tone="primary"
              />
              <StatCard label={t('usage.promptTokens')} value={formatNumber(dashboard.totalPromptTokens, language)} hint={t('usage.promptTokensHint')} icon={<Cpu className="size-4" />} />
              <StatCard label={t('usage.completionTokens')} value={formatNumber(dashboard.totalCompletionTokens, language)} hint={t('usage.completionTokensHint')} icon={<Gauge className="size-4" />} />
            </div>

            {dashboard.totalCalls === 0 ? (
              <EmptyState title={t('usage.emptyTitle')} description={t('usage.emptyDescription')} />
            ) : (
              <div className="grid gap-4 xl:grid-cols-[minmax(0,1.9fr)_minmax(19rem,1fr)]">
                <UsageTable kind="model" rows={dashboard.byModel} />
                <section>
                  <Card padding="sm" title={t('usage.callTypeTitle')}>
                    <div className="space-y-3">
                      {dashboard.byCallType.map((item) => (
                        <div key={item.callType}>
                          <div className="flex items-center justify-between gap-3 text-sm">
                            <span className="font-medium text-foreground">{getCallTypeLabel(item.callType, t)}</span>
                            <span className="text-secondary-text">{formatNumber(item.totalTokens, language)} tokens</span>
                          </div>
                          <WeightBar className="mt-1.5" percent={item.totalTokens / largestCallTypeTotal * 100} />
                          <p className="mt-1 text-xs text-secondary-text">
                            {t('usage.callTypeDetail', {
                              calls: formatNumber(item.calls, language),
                              prompt: formatNumber(item.promptTokens, language),
                              completion: formatNumber(item.completionTokens, language),
                            })}
                          </p>
                        </div>
                      ))}
                    </div>
                  </Card>
                </section>
              </div>
            )}

            <UsageTable kind="recent" rows={dashboard.recentCalls} filtered={Boolean(traceId)} />
          </>
        ) : null}
      </div>
    </AppPage>
  );
};

export default TokenUsagePage;
