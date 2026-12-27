import apiClient from './index';
import { toCamelCase } from './utils';
import type { Feed, MarketNews, QuantStudy, StudyInput } from '../types/quant';
import { API_BASE_URL } from '../utils/constants';

const root = '/api/v1/quant';

export const quantApi = {
  async providers(signal: AbortSignal) {
    return toCamelCase<Feed[]>((await apiClient.get(`${root}/providers`, { signal })).data);
  },
  async research(input: StudyInput, signal: AbortSignal) {
    const { symbol, provider, interval, limit, strategy, fast, slow } = input;
    const response = await apiClient.post(`${root}/research`, {
      symbol, provider, interval, limit,
      plan: {
        strategy, fast, slow,
        costs: {
          capital: input.capital, allocation_pct: input.allocationPct, fee_bps: input.feeBps,
          slippage_bps: input.slippageBps, stop_loss_pct: input.stopLossPct, max_drawdown_pct: input.maxDrawdownPct,
        },
      },
    }, { signal, timeout: 60_000 });
    return toCamelCase<QuantStudy>(response.data);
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
