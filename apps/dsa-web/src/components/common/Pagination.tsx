import { ChevronLeft, ChevronRight } from 'lucide-react';
import { useUiLanguage } from '../../contexts/UiLanguageContext';
import { cn } from '../../utils/cn';
import { Button } from '../ui/button';

interface PaginationProps {
  currentPage: number;
  totalPages: number;
  onPageChange: (page: number) => void;
  className?: string;
}

export function Pagination({ currentPage, totalPages, onPageChange, className }: PaginationProps) {
  const { t } = useUiLanguage();
  if (totalPages <= 1) return null;

  const pages = new Set([1]);
  for (let page = Math.max(1, currentPage - 2); page <= Math.min(currentPage + 2, totalPages); page++) {
    pages.add(page);
  }
  pages.add(totalPages);

  return (
    <nav
      aria-label={t('common.pagination')}
      className={cn('flex flex-wrap items-center justify-center gap-1.5 tabular-nums', className)}
    >
      <Button
        type="button" variant="outline" size="icon"
        aria-label={t('common.previousPage')}
        disabled={currentPage === 1}
        onClick={() => onPageChange(currentPage - 1)}
      >
        <ChevronLeft className="size-4" />
      </Button>
      <span className="px-3 text-sm sm:hidden" aria-current="page">{currentPage} / {totalPages}</span>
      {[...pages].map((page, index, items) => (
        <span key={page} className="hidden items-center gap-1.5 sm:flex">
          {index > 0 && page > items[index - 1] + 1 && <span className="px-1 text-muted-foreground">…</span>}
          <Button
            type="button" variant={page === currentPage ? 'default' : 'ghost'}
            size="sm" className="min-w-9 px-2"
            aria-current={page === currentPage ? 'page' : undefined}
            onClick={() => onPageChange(page)}
          >
            {page}
          </Button>
        </span>
      ))}
      <Button
        type="button" variant="outline" size="icon"
        aria-label={t('common.nextPage')}
        disabled={currentPage === totalPages}
        onClick={() => onPageChange(currentPage + 1)}
      >
        <ChevronRight className="size-4" />
      </Button>
    </nav>
  );
}
