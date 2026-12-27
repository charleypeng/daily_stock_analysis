export function number(value: number | null | undefined, digits = 2) {
  if (value == null || !Number.isFinite(value)) return '—';
  return value.toLocaleString('en-US', { minimumFractionDigits: digits, maximumFractionDigits: digits });
}

export function price(value: number) {
  return number(value, value < 0.01 ? 8 : value < 1 ? 5 : value < 10 ? 3 : 2);
}

export function pct(value: number | null | undefined) {
  return value == null || !Number.isFinite(value) ? '—' : `${value > 0 ? '+' : ''}${number(value)}%`;
}

export function tone(value: number | null | undefined) {
  return !value ? 'text-foreground' : value > 0 ? 'text-price-up' : 'text-price-down';
}

export function utc(time: string, seconds = false) {
  return new Date(time).toISOString().slice(0, seconds ? 19 : 16).replace('T', ' ');
}
