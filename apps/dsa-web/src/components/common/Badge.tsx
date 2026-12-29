import type React from 'react';
import { Badge as BadgePrimitive } from '../ui/badge';
import { cn } from '../../utils/cn';

type BadgeVariant = 'default' | 'success' | 'warning' | 'danger' | 'info' | 'history' | 'gain' | 'loss';

interface BadgeProps extends React.HTMLAttributes<HTMLSpanElement> {
  children: React.ReactNode;
  variant?: BadgeVariant;
  size?: 'sm' | 'md';
  glow?: boolean;
  className?: string;
  style?: React.CSSProperties;
}

const variantStyles: Record<BadgeVariant, string> = {
  gain: 'border-[var(--home-price-up)]/20 bg-[var(--home-price-up)]/10 text-price-up',
  loss: 'border-[var(--home-price-down)]/20 bg-[var(--home-price-down)]/10 text-price-down',
  default: 'border-border bg-muted text-secondary-text',
  success: 'border-success/20 bg-success/10 text-success',
  warning: 'border-warning/20 bg-warning/10 text-warning',
  danger: 'border-danger/20 bg-danger/10 text-danger',
  info: 'border-cyan/30 bg-cyan/12 text-cyan',
  history: 'border-purple/20 bg-purple/10 text-purple',
};

export const Badge: React.FC<BadgeProps> = ({
  children,
  variant = 'default',
  size = 'sm',
  glow = false,
  className = '',
  style,
  ...rest
}) => {
  const sizeStyles = size === 'sm' ? 'px-2 py-0.5 text-xs' : 'px-3 py-1 text-sm';

  return (
    <BadgePrimitive
      {...rest}
      style={style}
      className={cn(
        'max-w-full shrink whitespace-normal',
        sizeStyles,
        variantStyles[variant],
        glow && 'font-semibold',
        className,
      )}
    >
      {children}
    </BadgePrimitive>
  );
};
