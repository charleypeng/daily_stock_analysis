import { StrictMode } from 'react';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { quantApi } from '../../../api/quant';
import { QUANT_TEXT } from '../../../locales/quantLab';
import type { MarketQuote } from '../../../types/quant';
import { formatQuantity } from '../quant/format';
import { MarketTape } from '../quant/MarketTape';
import { QuoteMonitor } from '../quant/QuoteMonitor';

vi.mock('../../../api/quant', () => ({ quantApi: { quote: vi.fn(), stream: vi.fn() } }));
const read = vi.mocked(quantApi.quote);
const text = QUANT_TEXT.en;

function snapshot(changes: Partial<MarketQuote> = {}): MarketQuote {
  return {
    instrument: { symbol: 'AAPL', kind: 'equity', currency: 'USD' },
    price: 198.12, bid: null, ask: null, volume: 0, volumeWindow: 'session', changePct: -1.25,
    changeWindow: 'session', source: 'futu', quality: 'current',
    eventTime: new Date().toISOString(), fetchedAt: new Date().toISOString(), ...changes,
  };
}

async function advance(ms: number) {
  await act(async () => { await vi.advanceTimersByTimeAsync(ms); });
}

async function start() {
  render(<StrictMode><QuoteMonitor text={text} symbol="AAPL" provider="equities" /></StrictMode>);
  expect(read).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: text.quoteStart }));
  await advance(0);
  expect(read).toHaveBeenCalledTimes(1);
  expect(read).toHaveBeenCalledWith('AAPL', 'equities', expect.any(AbortSignal));
}

it('keeps satoshis, zero and unavailable quantities distinct', () => {
  expect(formatQuantity(1e-8)).toBe('0.00000001');
  expect(formatQuantity(0.10000004, 4)).toBe('0.10000004');
  expect(formatQuantity(0.7)).toBe('0.700000');
  expect(formatQuantity(1e-10)).toBe('<0.00000001');
  expect(formatQuantity(0)).toBe('0.000000');
  expect(formatQuantity(null)).toBe('—');
  expect(formatQuantity(NaN)).toBe('—');
});

it('displays a four-satoshi live print and clears it on disconnect', () => {
  const stream = Object.assign(new EventTarget(), { close: vi.fn() });
  vi.mocked(quantApi.stream).mockReturnValueOnce(stream as unknown as EventSource);
  const { unmount } = render(<MarketTape text={text} symbol="BTC-USD" source="coinbase" tradeLimit={300} canStream />);
  fireEvent.click(screen.getByRole('button', { name: text.start }));
  const data = JSON.stringify({
    tick: { source: 'coinbase', event_time: '2025-01-01T00:00:10Z', price: 74000, size: 4e-8, side: 'buy' },
    signal: 'warmup', imbalance: null, return_bps: 0, vwap: 74000, equity: 100000, lag_ms: 20,
    stats: { accepted: 1, duplicate: 0, late: 0, stale: 0, gaps: 0, blocked: 0 },
  });
  const print = () => act(() => { stream.dispatchEvent(new MessageEvent('tick', { data })); });
  print();
  expect(screen.getByText('2025-01-01 00:00:10 UTC · 0.00000004 BTC')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: text.disconnect }));
  expect(stream.close).toHaveBeenCalledTimes(1);
  print();
  expect(screen.queryByText(/0\.00000004 BTC/)).not.toBeInTheDocument();
  unmount();
});

describe('On-demand quotes', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    read.mockReset();
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
    vi.useRealTimers();
  });

  it('expires quotes between polls, keeps session zeroes and clears failed snapshots', async () => {
    read.mockResolvedValueOnce(snapshot({ eventTime: new Date(Date.now() - 58_000).toISOString() }))
      .mockRejectedValueOnce(new Error('offline'))
      .mockResolvedValueOnce(snapshot({ eventTime: null, quality: 'unknown' }));
    await start();
    const region = () => screen.getByRole('region', { name: text.quoteLabel });
    expect(region()).toHaveTextContent('198.12 USD');
    expect(region()).toHaveTextContent('Session -1.25%');
    expect(region()).toHaveTextContent('0 shares');
    expect(region()).not.toHaveTextContent(text.quoteStale);
    await advance(2000);
    expect(region()).toHaveTextContent(text.quoteStale);
    await advance(28_000);
    expect(screen.queryByRole('region')).not.toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent(text.quoteFailure);
    await advance(30_000);
    expect(region()).toHaveTextContent(text.quoteUnknown);
    expect(region()).toHaveTextContent(text.fetched);
    fireEvent.click(screen.getByRole('button', { name: text.quoteStop }));
    await advance(60_000);
    expect(read).toHaveBeenCalledTimes(3);
  });

  it('aborts when hidden, never overlaps requests and ignores a late response after resuming', async () => {
    const hidden = vi.spyOn(document, 'hidden', 'get').mockReturnValue(false);
    let resolve!: (quote: MarketQuote) => void;
    read.mockImplementationOnce(() => new Promise(r => { resolve = r; }))
      .mockResolvedValueOnce(snapshot({ price: 200.13 }));
    await start();
    await advance(70_000);
    expect(read).toHaveBeenCalledTimes(1);
    hidden.mockReturnValue(true);
    fireEvent(document, new Event('visibilitychange'));
    expect(read.mock.calls[0][2].aborted).toBe(true);
    await advance(60_000);
    expect(read).toHaveBeenCalledTimes(1);
    hidden.mockReturnValue(false);
    fireEvent(document, new Event('visibilitychange'));
    await advance(0);
    await act(async () => resolve(snapshot()));
    expect(screen.getByRole('region')).toHaveTextContent('200.13 USD');
    expect(read).toHaveBeenCalledTimes(2);
    cleanup();
    await advance(30_000);
    expect(read).toHaveBeenCalledTimes(2);
  });

  it('does not show another asset in an active study', async () => {
    read.mockResolvedValue(snapshot({ instrument: { symbol: 'MSFT', kind: 'equity', currency: 'USD' } }));
    await start();
    expect(screen.getByRole('status')).toHaveTextContent(text.quoteFailure);
    expect(screen.queryByText(/198\.12/)).not.toBeInTheDocument();
  });
});
