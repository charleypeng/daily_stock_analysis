import { ArrowDownRight, ArrowUpRight } from 'lucide-react';
import type { ReportMeta } from '../../types/analysis';
import { cn } from '../../utils/cn';
import { formatPriceChange, formatQuotedPrice } from '../../utils/format';
import { getReportText, normalizeReportLanguage } from '../../utils/reportLanguage';

type ReportQuoteProps = Pick<ReportMeta, 'currentPrice' | 'changePct' | 'reportLanguage'>;

export function ReportQuote({ currentPrice, changePct, reportLanguage }: ReportQuoteProps) {
  if (currentPrice == null || !Number.isFinite(currentPrice) || currentPrice <= 0) return null;
  const text = getReportText(normalizeReportLanguage(reportLanguage));
  const hasChange = changePct != null && Number.isFinite(changePct);
  const movement = hasChange ? Math.sign(changePct) : 0;
  const Arrow = movement > 0 ? ArrowUpRight : ArrowDownRight;

  return (
    <div className="min-w-0 text-left">
      <span className="text-xs font-medium text-muted-foreground">{text.reportPrice}</span>
      <div className="my-1 break-all text-[clamp(1.6rem,4.2cqw,2.25rem)] font-semibold leading-tight tracking-tight tabular-nums">
        {formatQuotedPrice(currentPrice)}
      </div>
      {hasChange && (
        <div className={cn(
          'inline-flex items-center gap-0.5 text-sm font-semibold tabular-nums',
          movement > 0 ? 'text-price-up' : movement < 0 ? 'text-price-down' : 'text-muted-foreground',
        )}>
          {movement !== 0 && <Arrow className="size-4" aria-hidden="true" />}
          <span>{formatPriceChange(changePct)}</span>
        </div>
      )}
    </div>
  );
}
