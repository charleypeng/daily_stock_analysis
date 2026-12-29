import { cn } from '../../utils/cn';
import { Button } from '../ui/button';

interface SegmentedControlProps<T extends string> {
  options: ReadonlyArray<{ key: T; label: string }>;
  value: T;
  onChange: (value: T) => void;
  label: string;
  className?: string;
}

export function SegmentedControl<T extends string>({
  options, value, onChange, label, className,
}: SegmentedControlProps<T>) {
  return (
    <div role="group" aria-label={label} className={cn('inline-flex min-w-0 gap-1 rounded-lg bg-muted p-1', className)}>
      {options.map(option => (
        <Button
          key={option.key}
          type="button"
          variant="ghost"
          size="sm"
          aria-pressed={value === option.key}
          className="h-8 min-w-0 flex-1 whitespace-nowrap rounded-md px-2.5 aria-pressed:bg-card aria-pressed:text-primary aria-pressed:shadow-sm"
          onClick={() => onChange(option.key)}
        >
          {option.label}
        </Button>
      ))}
    </div>
  );
}
