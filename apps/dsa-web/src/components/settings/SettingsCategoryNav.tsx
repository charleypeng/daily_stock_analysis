import type React from 'react';
import { Bell, Bot, Database, Layers3, LineChart, Settings2, SlidersHorizontal } from 'lucide-react';
import type { LucideIcon } from 'lucide-react';
import { Badge } from '../common';
import { Button } from '../ui/button';
import { useUiLanguage } from '../../contexts/UiLanguageContext';
import { getCategoryDescription, getCategoryTitle } from '../../utils/systemConfigI18n';
import type { SystemConfigCategory, SystemConfigCategorySchema, SystemConfigItem } from '../../types/systemConfig';
import { cn } from '../../utils/cn';

interface SettingsCategoryNavProps {
  categories: SystemConfigCategorySchema[];
  itemsByCategory: Record<string, SystemConfigItem[]>;
  activeCategory: string;
  onSelect: (category: string) => void;
}

const categoryIconMap: Partial<Record<SystemConfigCategory, LucideIcon>> = {
  system: Settings2,
  base: SlidersHorizontal,
  data_source: Database,
  ai_model: Layers3,
  notification: Bell,
  agent: Bot,
  backtest: LineChart,
};

export const SettingsCategoryNav: React.FC<SettingsCategoryNavProps> = ({
  categories,
  itemsByCategory,
  activeCategory,
  onSelect,
}) => {
  const { language, t } = useUiLanguage();

  return (
    <nav
      className="min-w-0 rounded-xl border border-border bg-card p-2 shadow-soft-card lg:max-h-[calc(var(--workspace-height)-2rem)] lg:overflow-y-auto"
      aria-label={t('settings.categoryNavTitle')}
    >
      <div className="hidden px-2 pb-3 pt-2 lg:block">
        <p className="text-sm font-semibold text-foreground">{t('settings.categoryNavTitle')}</p>
        <p className="mt-1 text-xs leading-relaxed text-muted-foreground">{t('settings.categoryNavDescription')}</p>
      </div>

      <div className="flex gap-1 overflow-x-auto p-1 lg:block lg:space-y-1.5 lg:overflow-visible">
        {categories.map((category) => {
          const isActive = category.category === activeCategory;
          const count = (itemsByCategory[category.category] || []).length;
          const title = getCategoryTitle(category.category, category.title, language);
          const description = getCategoryDescription(category.category, category.description, language);
          const Icon = categoryIconMap[category.category] ?? Layers3;

          return (
            <Button
              variant="ghost"
              key={category.category}
              type="button"
              className={cn(
                'h-auto shrink-0 justify-start px-2.5 py-2 text-left lg:w-full lg:items-start lg:py-2.5',
                isActive && 'bg-primary/10 text-primary hover:bg-primary/15 hover:text-primary',
              )}
              onClick={() => onSelect(category.category)}
              aria-current={isActive ? 'page' : undefined}
            >
              <Icon
                className={cn('h-4 w-4 shrink-0 lg:mt-0.5', isActive ? 'text-primary' : 'text-muted-foreground')}
                aria-hidden="true"
              />
              <span className="min-w-0 flex-1">
                <span className="block whitespace-nowrap text-sm font-medium lg:whitespace-normal">
                  {title}
                </span>
                {description ? (
                  <span className={cn('mt-1 hidden text-pretty text-xs leading-snug lg:line-clamp-2', isActive ? 'text-secondary-text' : 'text-muted-text')}>
                    {description}
                  </span>
                ) : null}
              </span>
              <Badge
                className={cn('shrink-0 px-1.5 py-0 text-[11px] tabular-nums', isActive && 'border-primary/20 bg-card text-primary')}
              >
                {count}
              </Badge>
            </Button>
          );
        })}
      </div>
    </nav>
  );
};
