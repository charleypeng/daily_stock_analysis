import type React from 'react';
import { Card as CardPrimitive, CardHeader, CardTitle, CardDescription } from '../ui/card';
import { cn } from '../../utils/cn';

interface CardProps {
  title?: string;
  subtitle?: string;
  children: React.ReactNode;
  className?: string;
  style?: React.CSSProperties;
  variant?: 'default' | 'bordered' | 'gradient';
  hoverable?: boolean;
  padding?: 'none' | 'sm' | 'md' | 'lg';
}

export const Card: React.FC<CardProps> = ({
  title,
  subtitle,
  children,
  className = '',
  style,
  variant = 'default',
  hoverable = false,
  padding = 'md',
}) => {
  const paddingStyles = {
    none: '',
    sm: 'p-3.5',
    md: 'p-4 sm:p-5',
    lg: 'p-5 sm:p-6',
  };

  return (
    <CardPrimitive
      style={style}
      className={cn(
        paddingStyles[padding],
        variant === 'bordered' && 'shadow-none',
        hoverable && 'cursor-pointer transition-colors hover:border-primary/40',
        className,
      )}
    >
      {title || subtitle ? (
        <CardHeader className="mb-3 px-0 pt-0">
          {title && <CardTitle className="text-base leading-6">{title}</CardTitle>}
          {subtitle && <CardDescription className="text-xs leading-5">{subtitle}</CardDescription>}
        </CardHeader>
      ) : null}
      {children}
    </CardPrimitive>
  );
};
