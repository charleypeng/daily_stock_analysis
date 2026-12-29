import type React from 'react';
import { LoaderCircle } from 'lucide-react';
import { Button as ButtonPrimitive } from '../ui/button';
import { useUiLanguage } from '../../contexts/UiLanguageContext';
import { cn } from '../../utils/cn';

interface ButtonProps extends React.ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: 'primary' | 'secondary' | 'outline' | 'ghost' | 'gradient' | 'danger' | 'danger-subtle' | 'settings-primary' | 'settings-secondary' | 'action-primary' | 'action-secondary' | 'home-action-ai' | 'home-action-report';
  size?: 'xsm' | 'sm' | 'md' | 'lg' | 'xl';
  isLoading?: boolean;
  /** Custom loading text. */
  loadingText?: string;
  glow?: boolean;
}

const sizes = { xsm: 'xs', sm: 'sm', md: 'default', lg: 'lg', xl: 'xl' } as const;
const variants = {
  primary: 'default', gradient: 'default', 'settings-primary': 'default',
  secondary: 'outline', 'settings-secondary': 'outline', outline: 'outline',
  danger: 'destructive', 'danger-subtle': 'ghost', ghost: 'ghost',
  'action-primary': 'ghost', 'action-secondary': 'ghost',
  'home-action-ai': 'ghost', 'home-action-report': 'ghost',
} as const;

const ACTION_AI_STYLES = 'bg-[var(--home-action-ai-bg)] border border-[var(--home-action-ai-border)] text-[var(--home-action-ai-text)] hover:bg-[var(--home-action-ai-hover-bg)]';
const ACTION_REPORT_STYLES = 'bg-[var(--home-action-report-bg)] border border-[var(--home-action-report-border)] text-[var(--home-action-report-text)] hover:bg-[var(--home-action-report-hover-bg)]';

const accents: Partial<Record<keyof typeof variants, string>> = {
  'danger-subtle': 'border border-danger/60 bg-danger/10 text-danger hover:bg-danger/15 hover:text-danger',
  'action-primary': ACTION_AI_STYLES,
  'action-secondary': ACTION_REPORT_STYLES,
  'home-action-ai': ACTION_AI_STYLES,
  'home-action-report': ACTION_REPORT_STYLES,
};

export const Button: React.FC<ButtonProps> = ({
  children,
  variant = 'primary',
  size = 'md',
  isLoading = false,
  loadingText,
  glow = false,
  className = '',
  disabled,
  type = 'button',
  ...props
}) => {
  const { t } = useUiLanguage();
  return (
    <ButtonPrimitive
      type={type}
      aria-busy={isLoading || undefined}
      variant={variants[variant]}
      size={sizes[size]}
      data-variant={variant}
      className={cn(accents[variant], glow && 'shadow-sm', className)}
      disabled={disabled || isLoading}
      {...props}
    >
      {isLoading ? (
        <span className="flex items-center justify-center gap-2">
          <LoaderCircle aria-hidden="true" className="size-4 animate-spin" />
          {loadingText ?? t('common.processing')}
        </span>
      ) : (
        children
      )}
    </ButtonPrimitive>
  );
};
