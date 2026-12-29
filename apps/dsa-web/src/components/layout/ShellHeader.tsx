import { useEffect, useState } from 'react';
import { CalendarDays, Menu, PanelLeftClose, PanelLeftOpen, Search } from 'lucide-react';
import { useLocation } from 'react-router-dom';
import { useUiLanguage } from '../../contexts/UiLanguageContext';
import type { UiTextKey } from '../../i18n/uiText';
import { UiLanguageToggle } from '../i18n/UiLanguageToggle';
import { ThemeToggle } from '../theme/ThemeToggle';
import { Button } from '../ui/button';
import { DesktopUpdateIndicator } from './DesktopUpdateIndicator';

type ShellHeaderProps = {
  collapsed: boolean;
  onToggleSidebar: () => void;
  onOpenMobileNav: () => void;
  onOpenPalette: () => void;
};

const titles: Record<string, UiTextKey> = {
  '/': 'layout.researchDesk',
  '/chat': 'layout.route.chat.title',
  '/portfolio': 'layout.route.portfolio.title',
  '/screening': 'layout.route.screening.title',
  '/decision-signals': 'layout.route.decisionSignals.title',
  '/backtest': 'layout.route.backtest.title',
  '/alerts': 'layout.route.alerts.title',
  '/data': 'layout.route.dataCenter.title',
  '/usage': 'layout.route.usage.title',
  '/settings': 'layout.route.settings.title',
};

function LocalClock() {
  const [now, setNow] = useState(() => new Date());
  const { t, language } = useUiLanguage();
  useEffect(() => {
    const timer = window.setTimeout(() => setNow(new Date()), 60000 - now.getTime() % 60000);
    return () => window.clearTimeout(timer);
  }, [now]);

  return (
    <time
      dateTime={now.toISOString()}
      className="hidden items-center gap-2 text-xs text-muted-foreground md:flex"
    >
      <CalendarDays className="size-3.5" aria-hidden="true" />
      <span className="sr-only">{t('layout.localTime')}</span>
      {now.toLocaleDateString(language === 'zh' ? 'zh-CN' : 'en-US', {
        year: 'numeric', month: 'short', day: 'numeric', weekday: 'short',
      })}
      <span className="font-mono text-secondary-text">
        {now.toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit', hourCycle: 'h23' })}
      </span>
    </time>
  );
}

export function ShellHeader({ collapsed, onToggleSidebar, onOpenMobileNav, onOpenPalette }: ShellHeaderProps) {
  const { pathname } = useLocation();
  const { t } = useUiLanguage();
  const title = titles[pathname.replace(/\/$/, '') || '/'] ?? 'layout.appFallbackTitle';
  const ToggleIcon = collapsed ? PanelLeftOpen : PanelLeftClose;

  return (
    <header className="sticky top-0 z-30 flex h-[var(--shell-header-height)] items-center gap-1.5 border-b border-border bg-card px-2 sm:gap-3 sm:px-4">
      <Button type="button" variant="ghost" size="icon" className="lg:hidden" onClick={onOpenMobileNav} aria-label={t('layout.openNav')}>
        <Menu className="size-[19px]" />
      </Button>
      <Button
        type="button"
        variant="ghost"
        size="icon-sm"
        className="hidden lg:inline-flex"
        onClick={onToggleSidebar}
        aria-expanded={!collapsed}
        aria-controls="desktop-sidebar"
        aria-label={collapsed ? t('layout.expandSidebar') : t('layout.collapseSidebar')}
      >
        <ToggleIcon className="size-[17px]" />
      </Button>
      <span aria-hidden="true" className="hidden h-4 w-px bg-border lg:block" />
      <span className="min-w-0 flex-1 truncate text-sm font-semibold">{t(title)}</span>
      <LocalClock />
      <Button
        type="button"
        variant="ghost"
        size="icon"
        onClick={onOpenPalette}
        aria-label={t('palette.open')}
        aria-keyshortcuts="Control+k Meta+k"
        className="sm:h-8 sm:w-auto sm:gap-2 sm:border sm:border-border sm:bg-muted/50 sm:pl-2.5 sm:pr-1.5 sm:text-xs"
      >
        <Search className="size-4 sm:size-3.5" aria-hidden="true" />
        <span className="hidden sm:inline">{t('palette.triggerLabel')}</span>
        <kbd className="ml-5 hidden rounded border border-border bg-card px-1.5 py-0.5 font-sans text-[11px] text-muted-foreground sm:inline">
          {/Mac|iPhone|iPad/.test(navigator.platform) ? '⌘ K' : 'Ctrl K'}
        </kbd>
      </Button>
      <DesktopUpdateIndicator />
      <div className="flex items-center gap-0.5 lg:hidden">
        <UiLanguageToggle />
        <ThemeToggle />
      </div>
    </header>
  );
}
