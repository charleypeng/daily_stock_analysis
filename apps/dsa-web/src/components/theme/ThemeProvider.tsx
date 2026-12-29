import { useLayoutEffect, useMemo, type ReactNode } from 'react';
import { ThemeProvider as NextThemesProvider } from 'next-themes';
import { usePreference } from '../../hooks/usePreference';
import { PaletteContext, palettes } from './palette';

export function ThemeProvider({ children }: { children: ReactNode }) {
  const [palette, setPalette] = usePreference('dsa.palette', palettes);
  const value = useMemo(() => ({ palette, setPalette }), [palette, setPalette]);

  useLayoutEffect(() => {
    document.documentElement.dataset.palette = palette;
  }, [palette]);

  return (
    <NextThemesProvider attribute="class" defaultTheme="dark" enableSystem disableTransitionOnChange>
      <PaletteContext.Provider value={value}>{children}</PaletteContext.Provider>
    </NextThemesProvider>
  );
}
