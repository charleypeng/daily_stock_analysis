import { ChartNoAxesCombined, CircleDollarSign, Landmark, Wallet } from 'lucide-react';
import { useUiLanguage } from '../../contexts/UiLanguageContext';
import { PORTFOLIO_TEXT } from '../../locales/featureText';
import type { PortfolioSnapshotResponse } from '../../types/portfolio';
import { getPnlToneClass } from '../../utils/format';
import { formatAmount } from '../../utils/portfolioFormat';
import { StatCard } from '../common';

interface PortfolioMetricsProps {
  snapshot: PortfolioSnapshotResponse | null;
  complete: boolean;
}

export function PortfolioMetrics({ snapshot, complete }: PortfolioMetricsProps) {
  const { language } = useUiLanguage();
  const text = PORTFOLIO_TEXT[language];
  const pnl = complete && snapshot?.dataQuality !== 'partial' ? snapshot?.unrealizedPnl : null;
  const metrics = [
    { name: text.totalEquity, value: snapshot?.totalEquity, icon: Wallet, highlighted: true },
    { name: text.unrealizedPnl, value: pnl, icon: ChartNoAxesCombined, signed: true },
    { name: text.totalMarketValue, value: snapshot?.totalMarketValue, icon: Landmark },
    { name: text.totalCash, value: snapshot?.totalCash, icon: CircleDollarSign },
  ];
  return (
    <section className="grid grid-cols-2 gap-2 sm:gap-3 lg:grid-cols-4">
      {metrics.map(({ name, value, icon: Icon, highlighted, signed }) => (
        <StatCard
          key={name}
          label={name}
          icon={<Icon className="size-4" aria-hidden="true" />}
          tone={highlighted ? 'primary' : 'default'}
          className={highlighted ? 'border-primary/30 bg-primary/5' : undefined}
          valueClassName={signed ? getPnlToneClass(value) : undefined}
          value={value != null && Number.isFinite(value) && snapshot ? (
            <span className="flex flex-wrap items-baseline gap-x-1.5 gap-y-0.5">
              <span className="text-xs font-medium tracking-normal text-muted-foreground">{snapshot.currency}</span>
              {formatAmount(value, language, signed)}
            </span>
          ) : '--'}
        />
      ))}
    </section>
  );
}
