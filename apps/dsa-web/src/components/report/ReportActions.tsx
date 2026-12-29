import { BarChart3, FileText, MessageSquareText, RefreshCw } from 'lucide-react';
import { useUiLanguage } from '../../contexts/UiLanguageContext';
import { Button, Tooltip } from '../common';

interface ReportActionsProps {
  marketReview: boolean;
  busy: boolean;
  reviewing: boolean;
  saved: boolean;
  trendOpen: boolean;
  trendUnavailable: boolean;
  onReanalyze: () => void;
  onAsk: () => void;
  onReview: () => void;
  onToggleTrend: () => void;
  onOpenReport: () => void;
}

export function ReportActions({
  marketReview, busy, reviewing, saved, trendOpen, trendUnavailable,
  onReanalyze, onAsk, onReview, onToggleTrend, onOpenReport,
}: ReportActionsProps) {
  const { t } = useUiLanguage();
  const actions = [
    ...marketReview ? [] : [
      { label: t('home.reanalyze'), icon: RefreshCw, onClick: onReanalyze, disabled: busy || !saved },
      { label: t('home.askAi'), icon: MessageSquareText, onClick: onAsk, disabled: !saved },
    ],
    { label: t('home.historyTrend'), icon: BarChart3, onClick: onToggleTrend, disabled: !saved || trendUnavailable, pressed: trendOpen },
  ];

  return (
    <div className="@container">
      <div className="flex flex-wrap items-center justify-end gap-1.5">
        <h1 className="mr-auto hidden items-center gap-2 text-[15px] font-semibold @2xl:flex">
          <span className="h-4 w-1 rounded-full bg-primary" aria-hidden="true" />
          {marketReview ? t('home.marketReview') : t('home.reportOverview')}
        </h1>
        {marketReview && (
          <Button variant="secondary" size="sm" isLoading={reviewing} loadingText={t('home.submitMarketReview')} onClick={onReview}>
            <RefreshCw className="size-4" aria-hidden="true" />
            {t('home.rerunMarketReview')}
          </Button>
        )}
        {actions.map(({ label, icon: Icon, onClick, disabled, pressed }) => (
          <Tooltip key={label} content={label}>
            <Button
              variant={pressed ? 'home-action-ai' : 'ghost'}
              size="sm"
              disabled={disabled}
              aria-label={label}
              aria-pressed={pressed}
              onClick={onClick}
              className="gap-1.5 px-2.5"
            >
              <Icon className="size-4" aria-hidden="true" />
              <span className="hidden @xl:inline">{label}</span>
            </Button>
          </Tooltip>
        ))}
        <Button variant="secondary" size="sm" disabled={!saved} onClick={onOpenReport} className="ml-auto gap-1.5 px-3 @xl:ml-1">
          <FileText className="size-4 text-primary" aria-hidden="true" />
          {t('home.fullReport')}
        </Button>
      </div>
    </div>
  );
}
