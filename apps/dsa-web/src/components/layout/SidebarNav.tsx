import React, { useState } from 'react';
import { Activity, BarChart3, Bell, BriefcaseBusiness, Database, Gauge, Home, LogOut, MessageSquareQuote, Search, Settings2 } from 'lucide-react';
import { NavLink, useLocation } from 'react-router-dom';
import { useAuth } from '../../contexts/AuthContext';
import { useAgentChatStore } from '../../stores/agentChatStore';
import { useUiLanguage } from '../../contexts/UiLanguageContext';
import type { UiTextKey } from '../../i18n/uiText';
import { cn } from '../../utils/cn';
import { ConfirmDialog } from '../common/ConfirmDialog';
import { Tooltip } from '../common/Tooltip';
import { StatusDot } from '../common/StatusDot';
import { UiLanguageToggle } from '../i18n/UiLanguageToggle';
import { ThemeToggle } from '../theme/ThemeToggle';

type SidebarNavProps = {
  collapsed?: boolean;
  onNavigate?: () => void;
  variant?: 'default' | 'rail';
};

type NavItem = {
  key: string;
  labelKey: UiTextKey;
  to: string;
  icon: React.ComponentType<{ className?: string }>;
  exact?: boolean;
  badge?: 'completion';
};

type NavGroup = {
  key: 'research' | 'portfolio' | 'system';
  labelKey: UiTextKey;
  items: NavItem[];
};

const NAV_GROUPS: NavGroup[] = [
  {
    key: 'research',
    labelKey: 'layout.navGroup.research',
    items: [
      { key: 'home', labelKey: 'layout.nav.home', to: '/', icon: Home, exact: true },
      { key: 'chat', labelKey: 'layout.nav.chat', to: '/chat', icon: MessageSquareQuote, badge: 'completion' },
      { key: 'screening', labelKey: 'layout.nav.screening', to: '/screening', icon: Search },
    ],
  },
  {
    key: 'portfolio',
    labelKey: 'layout.navGroup.portfolio',
    items: [
      { key: 'portfolio', labelKey: 'layout.nav.portfolio', to: '/portfolio', icon: BriefcaseBusiness },
      { key: 'decision-signals', labelKey: 'layout.nav.decisionSignals', to: '/decision-signals', icon: Activity },
      { key: 'backtest', labelKey: 'layout.nav.backtest', to: '/backtest', icon: BarChart3 },
      { key: 'alerts', labelKey: 'layout.nav.alerts', to: '/alerts', icon: Bell },
    ],
  },
  {
    key: 'system',
    labelKey: 'layout.navGroup.system',
    items: [
      { key: 'data', labelKey: 'layout.nav.dataCenter', to: '/data', icon: Database },
      { key: 'usage', labelKey: 'layout.nav.usage', to: '/usage', icon: Gauge },
      { key: 'settings', labelKey: 'layout.nav.settings', to: '/settings', icon: Settings2 },
    ],
  },
];

export const SidebarNav: React.FC<SidebarNavProps> = ({ collapsed = false, onNavigate, variant = 'default' }) => {
  const { authEnabled, logout } = useAuth();
  const location = useLocation();
  const { t } = useUiLanguage();
  const completionBadge = useAgentChatStore((state) => state.completionBadge);
  const [showLogoutConfirm, setShowLogoutConfirm] = useState(false);
  const isRail = variant === 'rail';
  const itemClass = cn(
    'relative flex h-10 w-full shrink-0 items-center gap-3 rounded-lg text-[13px] font-medium text-secondary-text transition-colors hover:bg-hover hover:text-foreground',
    collapsed ? 'justify-center px-0' : 'justify-start px-3',
  );

  return (
    <div className="flex h-full min-h-0 w-full flex-col">
      {isRail && (
        <div className={cn(
          'flex h-[var(--shell-header-height)] shrink-0 items-center gap-2.5 border-b border-border',
          collapsed ? 'justify-center' : 'px-4',
        )}>
          <img src="/dsa.svg" className="size-7" alt={collapsed ? 'Daily Stock' : ''} />
          {!collapsed && <span className="whitespace-nowrap text-[17px] font-semibold tracking-tight">Daily Stock</span>}
        </div>
      )}
      <nav
        className="flex min-h-0 flex-1 flex-col gap-1 overflow-y-auto overscroll-contain px-2.5 py-3"
        aria-label={t('layout.mainNav')}
      >
        {NAV_GROUPS.map(({ key: groupKey, labelKey: groupLabel, items }, index) => (
          <React.Fragment key={groupKey}>
            {collapsed ? (
              index > 0 && <div className="mx-2 my-2 border-t border-border" aria-hidden="true" />
            ) : (
              <p className={cn('px-3 pb-1 pt-1.5 text-[11px] font-medium tracking-wide text-muted-foreground', index > 0 && 'mt-3')}>
                {t(groupLabel)}
              </p>
            )}
            {items.map(({ key, labelKey, to, icon: Icon, exact, badge }) => (
              <Tooltip key={key} content={collapsed && t(labelKey)} side="right" className="shrink-0">
                <NavLink
                  to={to}
                  end={exact}
                  onClick={onNavigate}
                  aria-label={t(labelKey)}
                  className={({ isActive }) => cn(
                    itemClass,
                    isActive && 'bg-primary/12 text-primary hover:bg-primary/15 hover:text-primary',
                  )}
                >
                  <Icon className="size-[17px] shrink-0" />
                  {!collapsed && <span className="truncate">{t(labelKey)}</span>}
                  {badge === 'completion' && completionBadge && (
                    <StatusDot
                      tone="info"
                      data-testid="chat-completion-badge"
                      className={cn('absolute right-3 border-2 border-card', collapsed && 'right-2 top-2')}
                      aria-label={t('layout.newChatMessage')}
                    />
                  )}
                </NavLink>
              </Tooltip>
            ))}
          </React.Fragment>
        ))}
      </nav>

      <div className="flex shrink-0 flex-col gap-0.5 border-t border-border p-2.5">
        <Tooltip content={collapsed && t('theme.toggle')} side="right" className="shrink-0">
          <ThemeToggle variant={isRail ? 'rail' : 'nav'} collapsed={collapsed} triggerClassName={itemClass} />
        </Tooltip>
        <Tooltip content={collapsed && t('language.toggle')} side="right" className="shrink-0">
          <UiLanguageToggle variant={isRail ? 'rail' : 'nav'} collapsed={collapsed} triggerClassName={itemClass} />
        </Tooltip>
        {authEnabled && (
          <Tooltip content={collapsed && t('layout.logout')} side="right" className="shrink-0">
            <button
              type="button"
              aria-label={t('layout.logout')}
              onClick={() => setShowLogoutConfirm(true)}
              className={itemClass}
            >
              <LogOut className="size-[17px]" />
              {!collapsed && <span>{t('layout.logout')}</span>}
            </button>
          </Tooltip>
        )}
      </div>

      <ConfirmDialog
        isOpen={showLogoutConfirm}
        title={t('layout.logoutTitle')}
        message={t(/^\/settings\/?$/.test(location.pathname) ? 'layout.logoutSettingsMessage' : 'layout.logoutMessage')}
        confirmText={t('layout.logoutConfirm')}
        cancelText={t('common.cancel')}
        isDanger
        onConfirm={() => {
          setShowLogoutConfirm(false);
          onNavigate?.();
          void logout();
        }}
        onCancel={() => setShowLogoutConfirm(false)}
      />
    </div>
  );
};
