import type React from 'react';
import { useEffect, useState } from 'react';
import { Outlet } from 'react-router-dom';
import { Drawer } from '../common/Drawer';
import { SidebarNav } from './SidebarNav';
import { CommandPalette } from './CommandPalette';
import { cn } from '../../utils/cn';
import { useUiLanguage } from '../../contexts/UiLanguageContext';

import { ShellHeader } from './ShellHeader';
import { usePreference } from '../../hooks/usePreference';

const sidebarModes = ['open', 'collapsed'] as const;

type ShellProps = {
  children?: React.ReactNode;
};

export const Shell: React.FC<ShellProps> = ({ children }) => {
  const [mobileOpen, setMobileOpen] = useState(false);
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [sidebar, setSidebar] = usePreference('dsa.sidebar', sidebarModes);
  const collapsed = sidebar === 'collapsed';
  const { t } = useUiLanguage();

  useEffect(() => {
    if (!mobileOpen) {
      return undefined;
    }

    const handleResize = () => {
      if (window.innerWidth >= 1024) {
        setMobileOpen(false);
      }
    };

    window.addEventListener('resize', handleResize);
    return () => {
      window.removeEventListener('resize', handleResize);
    };
  }, [mobileOpen]);

  return (
    <div>
      <div
        className="min-h-screen bg-background text-foreground"
        aria-hidden={paletteOpen ? true : undefined}
        inert={paletteOpen || undefined}
      >
        <div className="flex min-h-dvh">
          <aside
            id="desktop-sidebar"
            className={cn(
              'sticky top-0 z-40 hidden h-dvh shrink-0 flex-col border-r border-border bg-card lg:flex',
              collapsed ? 'w-16' : 'w-[184px] xl:w-[196px]',
            )}
            aria-label={t('layout.desktopSidebar')}
          >
            <SidebarNav collapsed={collapsed} variant="rail" />
          </aside>
          <div className="min-w-0 flex-1">
            <ShellHeader
              collapsed={collapsed}
              onToggleSidebar={() => setSidebar(collapsed ? 'open' : 'collapsed')}
              onOpenMobileNav={() => setMobileOpen(true)}
              onOpenPalette={() => setPaletteOpen(true)}
            />
            <main className="mx-auto min-w-0 max-w-[1800px]">
              {children ?? <Outlet />}
            </main>
          </div>
        </div>

        <Drawer
          isOpen={mobileOpen}
          onClose={() => setMobileOpen(false)}
          title={t('layout.navMenu')}
          width="max-w-xs"
          zIndex={90}
          side="left"
        >
          <SidebarNav onNavigate={() => setMobileOpen(false)} />
        </Drawer>
      </div>

      <CommandPalette
        isOpen={paletteOpen}
        onClose={() => setPaletteOpen(false)}
        onToggle={() => setPaletteOpen((prev) => !prev)}
      />
    </div>
  );
};
