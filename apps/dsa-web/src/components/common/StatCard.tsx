import { Card } from '../ui/card';
import type React from 'react';
import { cn } from '../../utils/cn';

interface StatCardProps {
  /** Metric label, such as "Total Return". */
  label: string;
  /** Metric value, including numbers or percentages. */
  value: React.ReactNode;
  /** Supporting text, such as "Up 5% vs last month". */
  hint?: React.ReactNode;
  /** Optional trailing icon. */
  icon?: React.ReactNode;
  valueClassName?: string;
  tone?: 'default' | 'primary' | 'success' | 'warning' | 'danger';
  /** Optional extra className. */
  className?: string;
}

const toneStyles = {
  default: 'text-muted-foreground',
  primary: 'text-primary',
  success: 'text-success',
  warning: 'text-warning',
  danger: 'text-danger',
};

export const StatCard: React.FC<StatCardProps> = ({
  label,
  value,
  hint,
  icon,
  tone = 'default',
  valueClassName,
  className = '',
}) => {
  return (
    <Card className={cn('flex flex-col justify-between gap-1.5 px-3.5 py-3 sm:px-4 sm:py-4', className)}>
      <div className="flex items-center justify-between gap-2 text-xs font-medium text-muted-foreground">
        <span>{label}</span>
        {icon && <span className={cn('shrink-0', toneStyles[tone])}>{icon}</span>}
      </div>
      <div className={cn(
        'text-[clamp(1.1rem,1.6vw,1.6rem)] font-semibold leading-tight tracking-tight tabular-nums [overflow-wrap:anywhere]',
        valueClassName,
      )}>
        {value}
      </div>
      {hint && <div className="text-xs leading-5 text-muted-foreground">{hint}</div>}
    </Card>
  );
};
