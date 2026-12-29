import { useContext, useId } from 'react';
import { Monitor, Moon, Sun } from 'lucide-react';
import { useTheme } from 'next-themes';
import { useUiLanguage } from '../../contexts/UiLanguageContext';
import { cn } from '../../utils/cn';
import { Button } from '../ui/button';
import {
  DropdownMenu, DropdownMenuContent, DropdownMenuLabel, DropdownMenuRadioGroup,
  DropdownMenuRadioItem, DropdownMenuSeparator, DropdownMenuTrigger,
} from '../ui/dropdown-menu';
import { PaletteContext, palettes } from './palette';

const modes = { light: Sun, dark: Moon, system: Monitor } as const;
const swatches = { cobalt: 'bg-blue-500', jade: 'bg-teal-500', amber: 'bg-amber-500', violet: 'bg-violet-500' };

interface ThemeToggleProps {
  variant?: 'default' | 'nav' | 'rail';
  collapsed?: boolean;
  triggerClassName?: string;
}

export function ThemeToggle({ variant = 'default', collapsed, triggerClassName }: ThemeToggleProps) {
  const modeLabelId = useId();
  const { theme, setTheme } = useTheme();
  const { palette, setPalette } = useContext(PaletteContext);
  const { t } = useUiLanguage();
  const mode = theme === 'light' || theme === 'system' ? theme : 'dark';
  const Icon = modes[mode];
  const inSidebar = variant !== 'default';

  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button
          type="button"
          aria-label={t('theme.toggle')}
          variant="ghost"
          size={inSidebar && !collapsed ? 'sm' : 'icon'}
          className={cn('data-[state=open]:bg-muted', triggerClassName)}
        >
          <Icon aria-hidden="true" className="size-[17px]" />
          {inSidebar && !collapsed && (
            <>
              <span>{t('theme.theme')}</span>
              <span aria-hidden="true" className={cn('ml-auto size-2.5 rounded-full', swatches[palette])} />
            </>
          )}
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent
        aria-labelledby={modeLabelId}
        side={inSidebar ? 'right' : 'bottom'}
        align="end"
        sideOffset={8}
        collisionPadding={10}
        className="w-48"
      >
        <DropdownMenuLabel id={modeLabelId}>{t('theme.menu')}</DropdownMenuLabel>
        <DropdownMenuRadioGroup value={mode} onValueChange={setTheme} aria-label={t('theme.menu')}>
          {(['light', 'dark', 'system'] as const).map(key => {
            const ModeIcon = modes[key];
            return (
              <DropdownMenuRadioItem key={key} value={key}>
                <ModeIcon aria-hidden="true" className="size-4 text-muted-foreground" />
                {t(`theme.${key}`)}
              </DropdownMenuRadioItem>
            );
          })}
        </DropdownMenuRadioGroup>
        <DropdownMenuSeparator />
        <DropdownMenuLabel>{t('theme.palette')}</DropdownMenuLabel>
        <DropdownMenuRadioGroup value={palette} onValueChange={setPalette} aria-label={t('theme.palette')}>
          {palettes.map(key => (
            <DropdownMenuRadioItem key={key} value={key}>
              <span aria-hidden="true" className={cn('mx-0.5 size-3 rounded-full', swatches[key])} />
              {t(`theme.${key}`)}
            </DropdownMenuRadioItem>
          ))}
        </DropdownMenuRadioGroup>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
