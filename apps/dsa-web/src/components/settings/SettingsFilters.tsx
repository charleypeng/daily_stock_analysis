import { useRef } from 'react';
import { Search, X } from 'lucide-react';
import { useUiLanguage } from '../../contexts/UiLanguageContext';
import { SegmentedControl } from '../common/SegmentedControl';
import { Button } from '../ui/button';
import { Card } from '../ui/card';
import { Input } from '../ui/input';

export type SettingsMode = 'all' | 'essential';

interface SettingsFiltersProps {
  query: string;
  onQueryChange: (query: string) => void;
  mode: SettingsMode;
  onModeChange: (mode: SettingsMode) => void;
}

export function SettingsFilters({ query, onQueryChange, mode, onModeChange }: SettingsFiltersProps) {
  const { t } = useUiLanguage();
  const searchInput = useRef<HTMLInputElement>(null);
  return (
    <Card className="mt-3 flex flex-col gap-2 p-3 sm:flex-row sm:items-center sm:justify-between">
      <div className="relative min-w-0 flex-1 sm:max-w-xl">
        <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden="true" />
        <Input
          ref={searchInput}
          type="search"
          value={query}
          onChange={event => onQueryChange(event.target.value)}
          placeholder={t('settings.searchPlaceholder')}
          aria-label={t('settings.searchPlaceholder')}
          className="h-10 pl-9 pr-10 [&::-webkit-search-cancel-button]:appearance-none [&::-webkit-search-decoration]:appearance-none"
        />
        {query && (
          <Button
            type="button"
            variant="ghost"
            size="icon-sm"
            onClick={() => {
              onQueryChange('');
              searchInput.current?.focus();
            }}
            aria-label={t('settings.searchClear')}
            className="absolute right-1 top-1/2 -translate-y-1/2"
          >
            <X className="size-4" aria-hidden="true" />
          </Button>
        )}
      </div>
      <SegmentedControl
        label={t('settings.modeLabel')}
        options={[
          { key: 'all', label: t('settings.modeAll') },
          { key: 'essential', label: t('settings.modeEssential') },
        ]}
        value={mode}
        onChange={onModeChange}
        className="sm:shrink-0 [&>button]:flex-auto [&>button]:px-2 [&>button]:text-xs"
      />
    </Card>
  );
}
