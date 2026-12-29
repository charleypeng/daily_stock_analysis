import { useEffect, useState, type ComponentProps, type ReactNode } from 'react';
import { BarChart3, History, ScanLine, Search } from 'lucide-react';
import { useUiLanguage } from '../../contexts/UiLanguageContext';
import { Button } from '../common';
import { MarketReviewRegionSelector } from '../market-review/MarketReviewRegionSelector';
import { StockAutocomplete } from '../StockAutocomplete';

interface AnalysisToolbarProps {
  query: string;
  invalid: boolean;
  onQueryChange: (query: string) => void;
  onSubmit: ComponentProps<typeof StockAutocomplete>['onSubmit'];
  onAnalyze: () => void;
  analyzing: boolean;
  notify: boolean;
  onNotifyChange: (notify: boolean) => void;
  regions: ComponentProps<typeof MarketReviewRegionSelector>;
  onReview: () => void;
  reviewing: boolean;
  onOpenHistory: () => void;
  children?: ReactNode;
}

export function AnalysisToolbar({
  query, invalid, onQueryChange, onSubmit, onAnalyze, analyzing,
  notify, onNotifyChange, regions, onReview, reviewing, onOpenHistory, children,
}: AnalysisToolbarProps) {
  const { t } = useUiLanguage();
  const [compact, setCompact] = useState(false);
  useEffect(() => {
    // The persistent sidebar and single-row toolbar also constrain small laptops.
    const compactQuery = window.matchMedia?.('(max-width: 639px), (min-width: 1024px) and (max-width: 1279px)');
    if (!compactQuery) return;
    const update = () => setCompact(compactQuery.matches);
    update();
    compactQuery.addEventListener('change', update);
    return () => compactQuery.removeEventListener('change', update);
  }, []);
  return (
    <header className="relative z-20 mb-3 flex shrink-0 flex-col gap-2 lg:mb-[var(--report-gap)] lg:flex-row lg:items-center lg:gap-4">
      <div className="relative flex min-w-0 flex-1 items-center gap-2">
        <Button
          variant="secondary" size="sm" onClick={onOpenHistory}
          className="size-10 shrink-0 px-0 md:hidden" aria-label={t('home.historyButton')}
        >
          <History className="size-[18px]" />
        </Button>
        <div className="relative min-w-0 flex-1">
          <Search className="pointer-events-none absolute left-3 top-1/2 z-10 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden="true" />
          <StockAutocomplete
            value={query}
            onChange={onQueryChange}
            onSubmit={onSubmit}
            ariaLabel={t('home.placeholder')}
            placeholder={t(compact ? 'home.shortPlaceholder' : 'home.placeholder')}
            disabled={analyzing}
            className={`h-10 text-ellipsis pl-9 ${invalid ? 'border-danger/50' : ''}`}
          />
        </div>
        {children}
        <Button
          onClick={onAnalyze}
          disabled={!query || analyzing}
          isLoading={analyzing}
          loadingText={t('home.analyzing')}
          className="shrink-0 gap-1.5 whitespace-nowrap px-3 sm:px-4"
        >
          <ScanLine className="hidden size-4 sm:block" aria-hidden="true" />
          {t('home.analyze')}
        </Button>
      </div>
      <div className="relative flex min-w-0 items-center gap-2 lg:border-l lg:border-border lg:pl-4">
        <label className="flex h-9 shrink-0 cursor-pointer select-none items-center gap-1.5 pr-1 text-xs text-secondary-text hover:text-foreground has-disabled:cursor-not-allowed has-disabled:opacity-50">
          <input
            type="checkbox"
            checked={notify}
            disabled={reviewing}
            onChange={(event) => onNotifyChange(event.target.checked)}
            className="size-3.5 rounded border-border accent-action"
          />
          <span className="max-sm:sr-only">{t('home.notify')}</span>
          <span aria-hidden="true" className="sm:hidden">{t('home.shortNotify')}</span>
        </label>
        <MarketReviewRegionSelector {...regions} disabled={reviewing} />
        <Button
          variant="secondary"
          isLoading={reviewing}
          loadingText={t('home.submitMarketReview')}
          onClick={onReview}
          className="shrink-0 gap-1.5 whitespace-nowrap px-2.5 text-[13px] sm:px-3"
        >
          <BarChart3 className="hidden size-4 sm:block" aria-hidden="true" />
          {t('home.marketReview')}
        </Button>
      </div>
    </header>
  );
}
