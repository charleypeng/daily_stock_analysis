import { useCallback, useEffect, useState } from 'react';

/** Keep a small, validated UI preference local to this browser and in sync across tabs. */
export function usePreference<T extends string>(key: string, options: readonly T[]) {
  const parse = useCallback((value: string | null) =>
    options.find(option => option === value) ?? options[0], [options]);
  const [value, setValue] = useState<T>(() => {
    try {
      return parse(localStorage.getItem(key));
    } catch {
      return options[0];
    }
  });

  useEffect(() => {
    const sync = (event: StorageEvent) => {
      if (event.key === key || event.key === null) setValue(parse(event.newValue));
    };
    window.addEventListener('storage', sync);
    return () => window.removeEventListener('storage', sync);
  }, [key, parse]);

  const select = useCallback((next: string) => {
    const preference = parse(next);
    setValue(preference);
    try {
      localStorage.setItem(key, preference);
    } catch {
      // Restricted browser storage. The current tab can still use the preference.
    }
  }, [key, parse]);
  return [value, select] as const;
}
