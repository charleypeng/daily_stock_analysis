import { createContext } from 'react';

export const palettes = ['cobalt', 'jade', 'amber', 'violet'] as const;
export const PaletteContext = createContext<{
  palette: typeof palettes[number];
  setPalette: (next: string) => void;
}>({ palette: palettes[0], setPalette: () => {} });
