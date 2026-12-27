export type Strategy = 'trend' | 'breakout' | 'reversion' | 'momentum' | 'walk_forward';
export type Interval = '1m' | '5m' | '15m' | '1h' | '1d';

export interface Feed {
  id: string;
  kind: 'equity' | 'spot';
  intervals: Interval[];
  maxBars: number;
  streaming: boolean;
  depth: boolean;
  maxTrades: number;
}

export interface MarketQuote {
  instrument: { symbol: string; kind: Feed['kind']; currency: string };
  source: string;
  price: number;
  bid: number | null;
  ask: number | null;
  volume: number | null;
  volumeWindow: 'session' | '24h' | null;
  changePct: number | null;
  changeWindow: 'session' | '24h' | null;
  quality: 'current' | 'stale' | 'unknown';
  eventTime: string | null;
  fetchedAt: string;
}

export interface StudyInput {
  symbol: string;
  provider: string;
  interval: Interval;
  limit: number;
  strategy: Strategy;
  fast: number;
  slow: number;
  capital: number;
  allocationPct: number;
  feeBps: number;
  slippageBps: number;
  stopLossPct: number;
  maxDrawdownPct: number;
}

export interface Bar {
  start: string;
  end: string;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number | null;
}

export interface Performance {
  netReturnPct: number;
  benchmarkReturnPct: number;
  excessPct: number;
  maxDrawdownPct: number;
  winRatePct: number | null;
  sharpe: number | null;
  sortino: number | null;
  closedTrades: number;
  fees: number;
  slippage: number;
  endEquity: number;
  halted: boolean;
}

export interface PaperFill {
  time: string;
  side: 'buy' | 'sell';
  price: number;
  quantity: number;
  fee: number;
  cash: number;
  realizedPnl: number | null;
  reason: 'signal' | 'stop' | 'drawdown';
  timing: 'open' | 'intrabar' | 'tick';
}

type PriceAdjustment = 'unknown' | 'unadjusted' | 'forward' | 'backward';

export interface QuantStudy {
  history: {
    instrument: MarketQuote['instrument'];
    source: string;
    priceAdjustment: PriceAdjustment;
    quality: MarketQuote['quality'];
    interval: Interval;
    requested: number;
    fetchedAt: string;
    fallbackFrom: string[];
    bars: Bar[];
  };
  plan: Pick<StudyInput, 'strategy' | 'fast' | 'slow'> & {
    costs: Omit<StudyInput, 'symbol' | 'provider' | 'interval' | 'limit' | 'strategy' | 'fast' | 'slow'>;
  };
  holdoutStart: string;
  latest: {
    asOf: string;
    activeStrategy: Strategy;
    target: 'flat' | 'long' | 'unavailable';
    reason: 'signal' | 'stale' | 'stop' | 'drawdown' | 'no_volume';
    factors: { close: number; fastMa: number; slowMa: number; momentumPct: number; atr14: number };
  };
  results: { strategy: Strategy; full: Performance; holdout: Performance }[];
  curve: { time: string; equity: number; benchmark: number; drawdownPct: number }[];
  fills: PaperFill[];
  folds: { trainedThrough: string; strategy: Strategy; testStart: string | null; testEnd: string | null }[];
}

export interface MarketNews {
  source: string;
  items: { title: string; url: string; publisher: string; publishedAt: string | null; seenAt: string | null }[];
}

export interface LiveTick {
  tick: { source: string; price: number; side: 'buy' | 'sell' | 'unknown'; eventTime: string; size: number };
  signal: 'warmup' | 'long' | 'flat' | 'hold' | 'halted';
  returnBps: number;
  vwap: number;
  imbalance: number | null;
  lagMs: number | null;
  quantity: number;
  equity: number;
  fill: PaperFill | null;
  stats: { accepted: number; duplicate: number; late: number; stale: number; gaps: number; blocked: number };
}


// Ticks pass through unchanged so JSON preserves the original UTC timestamps and trade ids.
export interface TickSample {
  ticks: Record<string, unknown>[];
  plan: { latency_ms: number; costs: { fee_bps: number; slippage_bps: number; allocation_pct: 20 } };
}

export interface TradeSnapshot {
  ticks: TickSample['ticks'];
  resolution: 's' | 'us';
  quality: 'current' | 'stale' | 'unknown';
}

export interface TickReport {
  latest: LiveTick;
  metrics: {
    start: string; end: string;
    netReturnPct: number; maxDrawdownPct: number; fees: number; slippage: number;
    buyVolume: number; sellVolume: number; unknownVolume: number; quotedTicks: number;
  };
  fills: PaperFill[];
}

export interface ResearchSample {
  // Keep the original transport keys for lossless replay and export.
  history: Record<string, unknown>;
  plan: Record<string, unknown>;
}

export interface ResearchRun {
  study: QuantStudy;
  sample: ResearchSample;
}

export interface Sweep {
  filled: number;
  unfilled: number;
  levelsUsed: number;
  complete: boolean;
  averagePrice: number | null;
  impactBps: number | null;
}

export interface PriceLevel { price: number; size: number }

export interface DepthView {
  book: {
    source: string;
    eventTime: string | null;
    fetchedAt: string;
    quality: 'current' | 'stale' | 'unknown';
    bids: PriceLevel[];
    asks: PriceLevel[];
  };
  mid: number;
  spread: number;
  spreadBps: number;
  bidSize: number;
  askSize: number;
  imbalance: number;
  quantity: number;
  buy: Sweep;
  sell: Sweep;
}

export interface ScreenResult {
  ranked: {
    symbol: string;
    source: string;
    priceAdjustment: PriceAdjustment;
    holdoutStart: string;
    latest: QuantStudy['latest'];
    holdout: Performance;
  }[];
  excluded: { symbol: string; reason: 'unavailable' | 'history' | 'stale' | 'target' }[];
}
