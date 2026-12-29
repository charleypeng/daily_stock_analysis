import { cn } from '../../utils/cn';

/** Decorative companion to a visible numeric value. Do not inflate small weights. */
export function WeightBar({ percent, className }: { percent: number; className?: string }) {
  return (
    <div aria-hidden="true" className={cn('h-1.5 overflow-hidden rounded-full bg-border/70', className)}>
      <div
        className="h-full rounded-full bg-primary"
        style={{ width: `${Number.isFinite(percent) ? Math.min(100, Math.max(0, percent)) : 0}%` }}
      />
    </div>
  );
}
