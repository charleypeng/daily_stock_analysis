import { getSentimentLabel, type ReportLanguage } from '../../types/analysis';
import { cn } from '../../utils/cn';
import { normalizeReportLanguage, getReportText } from '../../utils/reportLanguage';

interface ScoreGaugeProps {
  score: number;
  size?: 'sm' | 'md' | 'lg';
  showLabel?: boolean;
  className?: string;
  language?: ReportLanguage;
}

const widths = { sm: 'w-20', md: 'w-24', lg: 'w-28' };

/** Render the reported value immediately, including when switching between reports. */
export function ScoreGauge({ score, size = 'md', showLabel = true, className, language }: ScoreGaugeProps) {
  const locale = normalizeReportLanguage(language);
  const text = getReportText(locale);
  const valid = Number.isFinite(score) && score >= 0 && score <= 100;
  const label = valid ? getSentimentLabel(score, locale) : '—';
  const tone = !valid ? 'text-muted-foreground' : score >= 60 ? 'text-primary' : score >= 40 ? 'text-warning' : 'text-danger';

  return (
    <div className={cn('flex flex-col items-center gap-1', className)}>
      <div
        className={cn('relative', widths[size], tone)}
        role={valid ? 'meter' : undefined}
        aria-label={text.fearGreedIndex}
        aria-valuemin={valid ? 0 : undefined}
        aria-valuemax={valid ? 100 : undefined}
        aria-valuenow={valid ? score : undefined}
        aria-valuetext={valid ? `${score} / 100 · ${label}` : undefined}
      >
        <svg viewBox="0 0 112 62" fill="none" aria-hidden="true" className="block w-full">
          <path d="M6 56a50 50 0 0 1 100 0" stroke="hsl(var(--border))" strokeWidth="8" strokeLinecap="round" />
          {valid && score > 0 && (
            <path
              d="M6 56a50 50 0 0 1 100 0"
              pathLength="100"
              stroke="currentColor"
              strokeWidth="8"
              strokeLinecap="round"
              strokeDasharray={`${score} 100`}
            />
          )}
        </svg>
        <span className={cn('absolute inset-x-0 bottom-0 text-center font-semibold leading-none tracking-tight text-foreground tabular-nums', size === 'sm' ? 'text-xl' : 'text-[26px]')}>
          {valid ? score : '—'}
        </span>
      </div>
      {showLabel && <p className="flex flex-wrap items-center justify-center gap-1 text-xs text-muted-foreground">
        {text.fearGreedIndex}
        {valid && <span className={cn('font-semibold', tone)}>{label}</span>}
      </p>}
    </div>
  );
}
