import type { ReportLanguage } from '../../types/analysis';
import { cn } from '../../utils/cn';
import { formatPriceChange, formatQuotedPrice } from '../../utils/format';
import { getReportText } from '../../utils/reportLanguage';

interface PriceLevel {
  label: string;
  primary: string;
  note: string | null;
  tone: string;
}

interface PriceLevelGridProps {
  levels: PriceLevel[];
  reportPrice?: number;
  language: ReportLanguage;
}

// Compare only unambiguous scalar amounts in the report's native price unit.
// Ranges, conditional instructions and explicit currencies stay verbatim in the grid.
function comparablePrices(levels: PriceLevel[], price: number | undefined) {
  if (!levels.length || !price || !Number.isFinite(price) || price <= 0) return null;
  const values: number[] = [];
  for (const { primary, note } of levels) {
    if (note || !/^(?:\d{1,3}(?:[,，]\d{3})+|\d+)(?:\.\d+)?$/u.test(primary)) return null;
    const number = Number(primary.replace(/[,，]/g, ''));
    if (number <= 0 || !Number.isFinite(number / price * 100)) return null;
    values.push(number);
  }
  const min = Math.min(price, ...values);
  const max = Math.max(price, ...values);
  if (min === max) return null;

  const offset = (n: number) => 4 + ((n - min) / (max - min)) * 92;
  const positions = values.map(offset);
  // Ticks with overlapping centers suggest false precision on narrow screens.
  const distinct = positions.every((x, i) =>
    positions.slice(i + 1).every(y => Math.abs(x - y) > 5) && Math.abs(x - offset(price)) > 3,
  );
  return { price, anchor: offset(price), positions, distinct, values };
}

export function PriceLevelGrid({ levels, reportPrice, language }: PriceLevelGridProps) {
  const text = getReportText(language);
  const scale = comparablePrices(levels, reportPrice);

  const orderedLevels = levels.map((level, i) => ({ ...level, value: scale?.values[i] }));
  if (scale?.distinct) orderedLevels.sort((left, right) => (left.value ?? 0) - (right.value ?? 0));

  return (
    <div>
      {scale?.distinct && (
        <div aria-hidden="true" className="relative mb-2 hidden h-11 @min-[29rem]:block" data-testid="report-price-scale">
          <div className="absolute inset-x-0 bottom-2 h-1 rounded-full bg-border" />
          {levels.map(({ label, tone }, i) => (
            <div
              key={label}
              className="absolute bottom-1 size-3 -translate-x-1/2 rounded-full border-2 border-card ring-1"
              style={{ left: `${scale.positions[i]}%`, color: `var(${tone})`, backgroundColor: 'currentColor' }}
            />
          ))}
          <span
            className="absolute top-0 -translate-x-1/2 whitespace-nowrap rounded-md bg-muted px-2 py-1 text-xs font-medium tabular-nums"
            style={{ left: `clamp(5rem, ${scale.anchor}%, 100% - 5rem)` }}
          >
            {text.vsReportPrice} {formatQuotedPrice(scale.price)}
          </span>
          <span
            className="absolute bottom-0 h-5 w-0.5 -translate-x-1/2 rounded bg-foreground"
            style={{ left: `${scale.anchor}%` }}
          />
        </div>
      )}
      {scale && (
        <div className={scale.distinct ? 'mb-2 text-xs text-muted-foreground @min-[29rem]:hidden' : 'mb-2 text-xs text-muted-foreground'}>
          {text.vsReportPrice} {formatQuotedPrice(scale.price)}
        </div>
      )}
      <div className="grid grid-cols-2 gap-2 @min-[29rem]:grid-cols-4 @xl:gap-3">
        {orderedLevels.map(({ primary, label, note, tone, value }) => (
          <div key={label} className="home-strategy-card relative flex min-w-0 flex-col rounded-lg bg-muted/60 px-3 py-2">
            <div className="home-strategy-label flex items-start gap-1.5 text-xs text-secondary-text">
              <span className="mt-1 size-2 shrink-0 rounded-full" style={{ backgroundColor: primary ? `var(${tone})` : 'hsl(var(--border))' }} />
              {label}
            </div>
            <div className={cn('flex flex-wrap items-baseline gap-x-2 gap-y-0.5 pt-1 @min-[29rem]:@max-2xl:flex-col', scale && 'mt-auto')}>
              <span className="home-strategy-value text-lg font-semibold leading-snug tabular-nums [overflow-wrap:anywhere]">
                {primary || '—'}
              </span>
              {scale && value != null && (
                <span className="text-xs tabular-nums text-muted-foreground">
                  <span className="sr-only">{text.vsReportPrice} </span>
                  {formatPriceChange((value - scale.price) / scale.price * 100)}
                </span>
              )}
            </div>
            {note && <p className="mt-1 text-xs leading-relaxed text-muted-foreground [overflow-wrap:anywhere]">{note}</p>}
          </div>
        ))}
      </div>
    </div>
  );
}
