/** Only server-generated task IDs are valid usage filters. */
export function isUsageTraceId(value: unknown): value is string {
  return typeof value === 'string' && /^[a-f0-9]{32}$/.test(value);
}

export function usageTracePath(traceId: string): string {
  return `/usage?trace_id=${encodeURIComponent(traceId)}`;
}
