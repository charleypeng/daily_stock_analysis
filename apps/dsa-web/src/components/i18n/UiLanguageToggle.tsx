import { Languages } from 'lucide-react';
import { useUiLanguage } from '../../contexts/UiLanguageContext';
import { Button } from '../ui/button';

interface UiLanguageToggleProps {
  variant?: 'default' | 'nav' | 'rail';
  collapsed?: boolean;
  triggerClassName?: string;
}

export function UiLanguageToggle({ variant = 'default', collapsed, triggerClassName }: UiLanguageToggleProps) {
  const { language, setLanguage, t } = useUiLanguage();
  const showLabel = variant !== 'default' && !collapsed;
  return (
    <Button
      type="button"
      variant="ghost"
      size={showLabel ? 'sm' : 'icon'}
      className={triggerClassName ?? 'sm:w-auto sm:px-2'}
      aria-label={t('language.toggle')}
      onClick={() => setLanguage(language === 'zh' ? 'en' : 'zh')}
    >
      <Languages aria-hidden="true" className="size-[17px]" />
      {variant === 'default' && (
        <span className="sr-only sm:not-sr-only">{language === 'zh' ? t('language.uiLanguage') : t('language.current')}</span>
      )}
      {showLabel && (
        <>
          <span>{t('language.uiLanguage')}</span>
          <span className="ml-auto text-xs text-muted-foreground">{t(`language.short.${language}`)}</span>
        </>
      )}
    </Button>
  );
}
