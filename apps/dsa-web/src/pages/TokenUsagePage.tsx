import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { Activity, CircleDollarSign, Clock3, Cpu, Database, Gauge, RefreshCw } from 'lucide-react';
import { usageApi, type UsageDashboard, type UsageModelBreakdown, type UsagePeriod } from '../api/usage';
import type { ParsedApiError } from '../api/error';
import { ApiErrorAlert, AppPage, Card, EmptyState, PageHeader, StatCard } from '../components/common';
import { useUiLanguage } from '../contexts/UiLanguageContext';
import type { UiLanguage, UiTextKey, UiTextParams } from '../i18n/uiText';
import { cn } from '../utils/cn';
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

const ModelUsageCard: React.FC<{ model: UsageModelBreakdown; language: UiLanguage; t: Translate }> = ({ model, language, t }) => {
  return (
    <Card padding="sm" className="rounded-lg">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h3 className="truncate text-base font-semibold text-foreground">{model.model}</h3>
          <p className="mt-1 text-xs text-secondary-text">{t('usage.calls', { count: formatNumber(model.calls, language) })}</p>
        </div>
        <span className="rounded-full border border-cyan/20 bg-cyan/10 px-2 py-1 text-xs text-cyan">
          {formatNumber(model.totalTokens, language)} tokens
        </span>
      </div>
      <div className="mt-4 grid grid-cols-2 gap-3 text-sm sm:grid-cols-4">
        <div>
          <p className="text-xs text-secondary-text">Prompt</p>
          <p className="mt-1 font-medium text-foreground">{formatNumber(model.promptTokens, language)}</p>
        </div>
        <div>
          <p className="text-xs text-secondary-text">Completion</p>
          <p className="mt-1 font-medium text-foreground">{formatNumber(model.completionTokens, language)}</p>
        </div>
        <div>
          <p className="text-xs text-secondary-text">{t('usage.maxSingleCall')}</p>
          <p className="mt-1 font-medium text-foreground">{formatNumber(model.maxTotalTokens, language)}</p>
        </div>
        <div>
          <p className="text-xs text-secondary-text">{t('usage.costColumn')}</p>
          <p className="mt-1 break-words font-medium text-foreground">{reportedCost(model.reportedCostUsd)}</p>
        </div>
      </div>
    </Card>
  );
};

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
      <div className="space-y-5">
        <PageHeader
          eyebrow={t('usage.eyebrow')}
          title={t('usage.title')}
          description={t('usage.description')}
          actions={(
            <div className="flex flex-wrap items-center gap-2">
              <div className="inline-flex rounded-xl border border-border/70 bg-card/70 p-1">
                {PERIOD_OPTIONS.map((option) => (
                  <button
                    key={option}
                    type="button"
                    onClick={() => setPeriod(option)}
                    className={cn(
                      'rounded-lg px-3 py-1.5 text-sm transition-colors',
                      period === option
                        ? 'bg-cyan text-background shadow-soft-card'
                        : 'text-secondary-text hover:bg-hover hover:text-foreground'
                    )}
                  >
                    {t(PERIOD_LABEL_KEYS[option])}
                  </button>
                ))}
              </div>
              <button
                type="button"
                className="btn-secondary inline-flex items-center gap-2"
                onClick={() => void loadDashboard()}
                disabled={loading}
              >
                <RefreshCw className={cn('h-4 w-4', loading ? 'animate-spin' : '')} />
                {t('usage.refresh')}
              </button>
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
          <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-5">
            {Array.from({ length: 5 }).map((_, index) => (
              <div key={index} className="h-28 animate-pulse rounded-2xl border border-border/70 bg-card/60" />
            ))}
          </div>
        ) : null}

        {dashboard ? (
          <>
            <div className="grid gap-4 text-balance md:grid-cols-2 xl:grid-cols-5 [&_p]:tracking-wide">
              <StatCard label={t('usage.totalTokens')} value={formatNumber(dashboard.totalTokens, language)} hint={<span className="text-xs">{t('usage.dateRange', { from: dashboard.fromDate, to: dashboard.toDate })}</span>} icon={<Database className="h-5 w-5" />} tone="primary" />
              <StatCard label={t('usage.totalCalls')} value={formatNumber(dashboard.totalCalls, language)} hint={t('usage.totalCallsHint')} icon={<Activity className="h-5 w-5" />} />
              <StatCard label={t('usage.promptTokens')} value={formatNumber(dashboard.totalPromptTokens, language)} hint={t('usage.promptTokensHint')} icon={<Cpu className="h-5 w-5" />} />
              <StatCard label={t('usage.completionTokens')} value={formatNumber(dashboard.totalCompletionTokens, language)} hint={t('usage.completionTokensHint')} icon={<Gauge className="h-5 w-5" />} />
              <StatCard
                label={t('usage.cost')}
                value={reportedCost(dashboard.unpricedCalls ? null : dashboard.reportedCostUsd)}
                hint={dashboard.unpricedCalls
                  ? t('usage.unpriced', { count: formatNumber(dashboard.unpricedCalls, language) })
                  : t('usage.costHint')}
                icon={<CircleDollarSign className="h-5 w-5" />}
              />
            </div>

            {dashboard.totalCalls === 0 ? (
              <EmptyState title={t('usage.emptyTitle')} description={t('usage.emptyDescription')} />
            ) : (
              <div className="grid gap-5 xl:grid-cols-[minmax(0,1.25fr)_minmax(360px,0.75fr)]">
                <section className="space-y-4">
                  <div>
                    <h2 className="text-lg font-semibold text-foreground">{t('usage.modelUsage')}</h2>
                    <p className="mt-1 text-sm text-secondary-text">{t('usage.modelUsageDescription')}</p>
                  </div>
                  <div className="grid gap-4">
                    {dashboard.byModel.map((model) => (
                      <ModelUsageCard key={model.model} model={model} language={language} t={t} />
                    ))}
                  </div>
                </section>

                <section className="space-y-4">
                  <Card title={t('usage.callTypeTitle')} subtitle={t('usage.breakdown')} className="rounded-lg">
                    <div className="space-y-4">
                      {dashboard.byCallType.map((item) => (
                        <div key={item.callType}>
                          <div className="flex items-center justify-between gap-3 text-sm">
                            <span className="font-medium text-foreground">{getCallTypeLabel(item.callType, t)}</span>
                            <span className="text-secondary-text">{formatNumber(item.totalTokens, language)} tokens</span>
                          </div>
                          <div className="mt-2 h-2 overflow-hidden rounded-full bg-border/70">
                            <div
                              className="h-full rounded-full bg-cyan"
                              style={{ width: `${Math.max(4, (item.totalTokens / largestCallTypeTotal) * 100)}%` }}
                            />
                          </div>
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

            <section className="space-y-3">
              <div className="flex items-center justify-between gap-3">
                <div>
                  <h2 className="text-lg font-semibold text-foreground">{t('usage.recentCalls')}</h2>
                  <p className="mt-1 text-sm text-secondary-text">{t('usage.recentCallsDescription')}</p>
                </div>
                <Clock3 className="h-5 w-5 text-secondary-text" />
              </div>
              <div className="overflow-hidden rounded-2xl border border-border/70 bg-card/75 shadow-soft-card">
                <div className="overflow-x-auto">
                  <table aria-label={t('usage.recentCalls')} className="min-w-full divide-y divide-border/70 text-sm">
                    <thead className="bg-surface-2/70 text-left text-xs uppercase tracking-[0.16em] text-secondary-text">
                      <tr>
                        <th className="px-4 py-3 font-medium">{t('usage.table.time')}</th>
                        <th className="px-4 py-3 font-medium">{t('usage.table.type')}</th>
                        <th className="px-4 py-3 font-medium">{t('usage.table.model')}</th>
                        <th className="px-4 py-3 text-right font-medium">Prompt</th>
                        <th className="px-4 py-3 text-right font-medium">Completion</th>
                        <th className="px-4 py-3 text-right font-medium">Total</th>
                        <th className="px-4 py-3 text-right font-medium">{t('usage.costColumn')}</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-border/60">
                      {dashboard.recentCalls.length ? dashboard.recentCalls.map((item) => (
                        <tr key={item.id} className="hover:bg-hover/60">
                          <td className="whitespace-nowrap px-4 py-3 text-secondary-text">{formatDateTime(item.calledAt, language)}</td>
                          <td className="whitespace-nowrap px-4 py-3 text-foreground">
                            {getCallTypeLabel(item.callType, t)}
                            {!traceId && isUsageTraceId(item.traceId) && (
                              <Link className="block text-xs underline" title={item.traceId} to={usageTracePath(item.traceId)}>
                                {t('usage.task', { id: item.traceId.slice(0, 8) })}
                              </Link>
                            )}
                          </td>
                          <td className="min-w-56 px-4 py-3">
                            <div className="max-w-[18rem] truncate font-medium text-foreground">{item.model}</div>
                            {item.routeModel && item.routeModel !== item.model ? (
                              <div className="max-w-[18rem] truncate text-xs text-secondary-text">
                                {t('usage.routeModel', { model: item.routeModel })}
                              </div>
                            ) : null}
                            {item.gatewayRouteId && (
                              <div className="text-xs text-secondary-text">{t('usage.gatewayRoute', { id: item.gatewayRouteId })}</div>
                            )}
                            {item.stockCode ? <div className="text-xs text-secondary-text">{item.stockCode}</div> : null}
                          </td>
                          <td className="whitespace-nowrap px-4 py-3 text-right text-secondary-text">{formatNumber(item.promptTokens, language)}</td>
                          <td className="whitespace-nowrap px-4 py-3 text-right text-secondary-text">{formatNumber(item.completionTokens, language)}</td>
                          <td className="whitespace-nowrap px-4 py-3 text-right font-medium text-foreground">{formatNumber(item.totalTokens, language)}</td>
                          <td className="whitespace-nowrap px-4 py-3 text-right text-foreground">{reportedCost(item.reportedCostUsd)}</td>
                        </tr>
                      )) : (
                        <tr>
                          <td colSpan={7} className="px-4 py-8 text-center text-secondary-text">{t('usage.noRecentCalls')}</td>
                        </tr>
                      )}
                    </tbody>
                  </table>
                </div>
              </div>
            </section>
          </>
        ) : null}
      </div>
    </AppPage>
  );
};

export default TokenUsagePage;
