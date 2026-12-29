import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';
import { ThemeProvider } from '../ThemeProvider';
import { ThemeToggle } from '../ThemeToggle';

beforeAll(() => {
  Object.defineProperty(window, 'matchMedia', {
    writable: true,
    value: vi.fn().mockImplementation((query: string) => ({
      matches: query === '(prefers-color-scheme: dark)',
      media: query,
      onchange: null,
      addListener: vi.fn(),
      removeListener: vi.fn(),
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      dispatchEvent: vi.fn(),
    })),
  });
});

describe('ThemeToggle', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    localStorage.removeItem('dsa.palette');
    delete document.documentElement.dataset.palette;
  });

  it('validates preferences across tabs and restores the default when storage is cleared', () => {
    localStorage.setItem('dsa.palette', 'unknown');
    render(<ThemeProvider><ThemeToggle /></ThemeProvider>);
    const root = document.documentElement;
    expect(root.dataset.palette).toBe('cobalt');
    const storage = (key: string | null, newValue: string | null) => {
      act(() => { window.dispatchEvent(new StorageEvent('storage', { key, newValue })); });
    };
    storage('dsa.palette', 'jade');
    expect(root.dataset.palette).toBe('jade');
    storage('dsa.sidebar', 'collapsed');
    expect(root.dataset.palette).toBe('jade');
    storage(null, null);
    expect(root.dataset.palette).toBe('cobalt');
  });

  it('can change color in the current tab if persistence is unavailable', async () => {
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new Error('No storage'); });
    render(<ThemeProvider><ThemeToggle /></ThemeProvider>);
    fireEvent.keyDown(screen.getByRole('button', { name: '切换主题' }), { key: 'Enter' });
    fireEvent.click(await screen.findByRole('menuitemradio', { name: '紫罗兰' }));
    expect(document.documentElement.dataset.palette).toBe('violet');
  });

  it('opens the theme menu and shows all theme modes', async () => {
    render(
      <ThemeProvider>
        <ThemeToggle />
      </ThemeProvider>
    );

    fireEvent.keyDown(screen.getByRole('button', { name: '切换主题' }), { key: 'Enter' });

    expect(await screen.findByRole('menu', { name: '主题模式' })).toBeInTheDocument();
    expect(screen.getByRole('menuitemradio', { name: '浅色' })).toBeInTheDocument();
    expect(screen.getByRole('menuitemradio', { name: '深色' })).toBeInTheDocument();
    expect(screen.getByRole('menuitemradio', { name: '跟随系统' })).toBeInTheDocument();
  });
});
