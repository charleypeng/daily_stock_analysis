import type { QuantStudy, ResearchSample, StudyInput } from '../../../types/quant';

export async function readSample(file: File): Promise<ResearchSample> {
  if (file.size > 2 * 1024 * 1024) throw new Error('Sample too large');
  const data: unknown = JSON.parse(await file.text());
  if (!data || typeof data !== 'object' || Array.isArray(data)
      || Object.keys(data).length !== 2 || !('history' in data) || !('plan' in data)
      || !data.history || typeof data.history !== 'object' || !data.plan || typeof data.plan !== 'object'
      || !('bars' in data.history) || !Array.isArray(data.history.bars) || data.history.bars.length > 1000
      || !('instrument' in data.history) || !('interval' in data.history)) {
    throw new Error('Expected normalized history and plan');
  }
  // Only a normalized input pair goes to the application's replay endpoint.
  // The server validates every bar and cost. Never accept precomputed performance or an endpoint.
  return { history: data.history as Record<string, unknown>, plan: data.plan as Record<string, unknown> };
}

export function settingsFromStudy({ history, plan }: QuantStudy): StudyInput {
  return {
    symbol: history.instrument.symbol, provider: history.source, interval: history.interval,
    limit: history.bars.length, strategy: plan.strategy, fast: plan.fast, slow: plan.slow, ...plan.costs,
  };
}

export function downloadSample(sample: ResearchSample) {
  const url = URL.createObjectURL(new Blob([JSON.stringify(sample)], { type: 'application/json' }));
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = 'dsa-research.json';
  anchor.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
