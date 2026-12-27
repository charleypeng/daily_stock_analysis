import apiClient from './index';
import { toCamelCase } from './utils';
import type { DepthView, Feed, MarketNews, QuantStudy, ResearchRun, ResearchSample, ScreenResult, StudyInput } from '../types/quant';
import { API_BASE_URL } from '../utils/constants';

const root = '/api/v1/quant';

export function researchPlan(input: StudyInput) {
  const { strategy, fast, slow } = input;
  return {
    strategy, fast, slow,
    costs: {
      capital: input.capital, allocation_pct: input.allocationPct, fee_bps: input.feeBps,
      slippage_bps: input.slippageBps, stop_loss_pct: input.stopLossPct, max_drawdown_pct: input.maxDrawdownPct,
    },
  };
}

function normalized(data: ResearchSample): ResearchRun {
  return { study: toCamelCase<QuantStudy>(data), sample: { history: data.history, plan: data.plan } };
}

export const quantApi = {
  async providers(signal: AbortSignal) {
    return toCamelCase<Feed[]>((await apiClient.get(`${root}/providers`, { signal })).data);
  },
  async research(input: StudyInput, signal: AbortSignal) {
    const { symbol, provider, interval, limit } = input;
    const response = await apiClient.post(`${root}/research`, {
      symbol, provider, interval, limit, plan: researchPlan(input),
    }, { signal, timeout: 60_000 });
    return normalized(response.data);
  },
  async replay(sample: ResearchSample, signal: AbortSignal) {
    const response = await apiClient.post(`${root}/research/replay`, sample, { signal, timeout: 60_000 });
    return normalized(response.data);
  },
  async depth(symbol: string, provider: string, quantity: number, signal: AbortSignal) {
    const response = await apiClient.get(`${root}/depth`, { signal, params: { symbol, provider, quantity, levels: 10 } });
    return toCamelCase<DepthView>(response.data);
  },
  async screen(symbols: string[], input: StudyInput, signal: AbortSignal) {
    const response = await apiClient.post(`${root}/screen`, {
      symbols, limit: input.limit, plan: researchPlan(input),
    }, { signal, timeout: 120_000 });
    return toCamelCase<ScreenResult>(response.data);
  },
  async news(symbol: string, signal: AbortSignal) {
    const response = await apiClient.get(`${root}/news`, { signal, params: { symbol, limit: 4 } });
    return toCamelCase<MarketNews>(response.data);
  },
  stream(symbol: string, provider: string) {
    const query = new URLSearchParams({ symbol, provider });
    return new EventSource(`${API_BASE_URL.replace(/\/$/, '')}${root}/stream?${query}`, { withCredentials: true });
  },
};
