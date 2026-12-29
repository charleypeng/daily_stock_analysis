// @vitest-environment node

import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { runInNewContext } from 'node:vm';
import { describe, expect, it } from 'vitest';

const source = readFileSync(resolve(__dirname, '..', 'index.html'), 'utf8').match(/<script>([\s\S]+?)<\/script>/)?.[1] ?? '';

function bootstrap(settings: Record<string, string> | null, light = false) {
  const classes = new Set(['dark', 'light']);
  const root = {
    classList: {
      remove: (...names: string[]) => names.forEach(name => classes.delete(name)),
      add: (value: string) => classes.add(value),
    },
    style: {} as { colorScheme?: string },
    dataset: {} as { palette?: string },
  };
  runInNewContext(source, {
    document: { documentElement: root },
    localStorage: { getItem: (name: string) => {
      if (!settings) throw new Error('Storage disabled');
      return settings[name] ?? null;
    } },
    window: { matchMedia: (query: string) => ({ matches: light && query === '(prefers-color-scheme: light)' }) },
  });
  return { classes: [...classes], ...root.style, ...root.dataset };
}

describe('index.html theme bootstrap', () => {
  it('honors explicit choices and system mode before React mounts', () => {
    expect(bootstrap({ theme: 'system' }, true)).toEqual({ classes: ['light'], colorScheme: 'light' });
    expect(bootstrap({ theme: 'system' }).classes).toEqual(['dark']);
    expect(bootstrap({ theme: 'dark' }, true).classes).toEqual(['dark']);
    for (const palette of ['cobalt', 'jade', 'amber', 'violet']) {
      expect(bootstrap({ theme: 'light', 'dsa.palette': palette })).toEqual({ classes: ['light'], colorScheme: 'light', palette });
    }
  });

  it('defaults to dark and ignores invalid or inaccessible preferences', () => {
    for (const settings of [null, {}, { theme: 'invalid', 'dsa.palette': 'unrecognized' }]) {
      expect(bootstrap(settings, true)).toEqual({ classes: ['dark'], colorScheme: 'dark' });
    }
  });
});
