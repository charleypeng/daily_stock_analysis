import { expect, test } from '@playwright/test';

const time = (i: number) => new Date(Date.UTC(2025, 0, i + 1)).toISOString();
const price = (i: number) => 72000 + 52 * i + 3000 * Math.sin(i / 8) + 1450 * Math.sin(i / 4) + 330 * Math.sin(i * 5);
function fixture(symbol: string, strategy: string) {
  const bars = Array.from({ length: 240 }, (_, i) => ({
    start: time(i), end: time(i + 1), open: price(i), close: price(i + 1),
    high: Math.max(price(i), price(i + 1)) + 380, low: Math.min(price(i), price(i + 1)) - 520,
    volume: 1040 + 500 * Math.sin(i) + 70 * (i % 10),
  }));
  const ma = (n: number) => bars.slice(-n).reduce((sum, bar) => sum + bar.close, 0) / n;
  const results = ['trend', 'breakout', 'reversion', 'momentum', 'walk_forward'].map((rule, i) => ({
    strategy: rule,
    full: {
      net_return_pct: 12.65 - i, benchmark_return_pct: 8.96, excess_pct: 3.69 - i, max_drawdown_pct: -7.23 + i,
      win_rate_pct: 60, sharpe: 1.35 - i * 0.1, sortino: 1.57 - i * 0.15, closed_trades: 5,
      fees: 598.46, slippage: 302.87, end_equity: 112650,
    },
    holdout: { net_return_pct: 3.61 - i },
  }));
  return {
    history: {
      instrument: { symbol, currency: 'USD', kind: 'spot' }, interval: '1d',
      source: 'coinbase', price_adjustment: 'unadjusted', quality: 'current', fallback_from: [], bars, requested: 240, fetched_at: time(240),
    },
    latest: {
      active_strategy: strategy, as_of: time(240), target: ma(10) > ma(30) ? 'long' : 'flat', reason: 'signal',
      factors: { close: price(240), fast_ma: ma(10), slow_ma: ma(30), momentum_pct: (price(240) / price(210) - 1) * 100, atr_14: 1453.26 },
    },
    plan: { strategy, fast: 10, slow: 30, costs: { capital: 100000, allocation_pct: 90, fee_bps: 10, slippage_bps: 5, stop_loss_pct: 6, max_drawdown_pct: 15 } }, results, holdout_start: time(202),
    curve: Array.from({ length: 150 }, (_, i) => ({
      time: time(91 + i), equity: 100000 + i * 80 + Math.sin(i / 8) * 1800, benchmark: 100000 + i * 60 + Math.sin(i / 9) * 2500,
      drawdown_pct: -2.45,
    })),
    fills: [{ time: time(115), side: 'buy', price: 80123.45, quantity: 1.15, fee: 92.58, reason: 'signal', timing: 'open' }],
    folds: [{ trained_through: time(91), strategy: 'trend', test_start: time(91), test_end: time(111) }],
  };
}

for (const [language, theme, width] of [['zh', 'dark', 1440], ['en', 'light', 390]] as const) {
  test(`strategy lab renders research, replays and failed headlines (${language})`, async ({ page }, testInfo) => {
    const zh = language === 'zh';
    await page.setViewportSize({ width, height: 930 });
    await page.addInitScript(({ language, theme }) => {
      localStorage.setItem('dsa.uiLanguage', language);
      localStorage.setItem('theme', theme);
    }, { language, theme });
    let quotes = 0;
    let liveStudies = 0;
    let replays = 0;
    let tapeReads = 0;
    const delays: number[] = [];
    const prints = Array.from({ length: 35 }, (_, i) => ({
      symbol: 'BTC-USD', source: 'coinbase', price: 74000 + i * 5, size: i === 34 ? 4e-8 : 0.02,
      trade_id: String(i + 1), event_time: new Date(Date.UTC(2025, 0, 1, 0, 0, i)).toISOString(), side: i === 34 ? 'sell' : 'buy',
    }));
    await page.route('**/api/v1/**', route => {
      const path = new URL(route.request().url()).pathname;
      if (path.endsWith('/auth/status')) return route.fulfill({ json: { authEnabled: false, loggedIn: true, setupState: 'disabled' } });
      if (path.endsWith('/backtest/performance')) return route.fulfill({ json: { total_evaluations: 0 } });
      if (path.endsWith('/quant/providers')) return route.fulfill({ json: [
        { id: 'coinbase', intervals: ['1m', '1d'], kind: 'spot', max_bars: 300, max_trades: 1000, streaming: true, depth: true },
        { id: 'equities', intervals: ['1d'], kind: 'equity', max_bars: 1000, streaming: false },
      ] });
      if (path.endsWith('/quant/research/replay')) {
        const request = route.request().postDataJSON();
        replays++;
        expect(request.history.bars).toHaveLength(240);
        expect(request.history.fetched_at).toBe(time(240));
        expect(request.history.price_adjustment).toBe('unadjusted');
        expect(request.plan.costs.fee_bps).toBe(10);
        return route.fulfill({ json: fixture(request.history.instrument.symbol, request.plan.strategy) });
      }
      if (path.endsWith('/quant/quote')) {
        quotes++;
        const params = new URL(route.request().url()).searchParams;
        expect(params.get('provider')).toBe('coinbase');
        expect(params.get('symbol')).toBe('BTC-USD');
        const now = new Date().toISOString();
        return route.fulfill({ json: {
          instrument: { symbol: 'BTC-USD', kind: 'spot', currency: 'USD' }, source: 'coinbase',
          price: 80914.32, bid: 80914.31, ask: 80914.33, volume: 13024.6, volume_window: '24h',
          quality: 'current', event_time: now, fetched_at: now,
        } });
      }
      if (path.endsWith('/quant/trades')) {
        tapeReads++;
        expect(new URL(route.request().url()).searchParams.get('provider')).toBe('coinbase');
        return route.fulfill({ json: { ticks: prints, quality: 'current', resolution: 'us' } });
      }
      if (path.endsWith('/quant/replay')) {
        const { ticks, plan } = route.request().postDataJSON();
        expect(ticks).toEqual(prints);
        expect(plan.costs.allocation_pct).toBe(20);
        delays.push(plan.latency_ms);
        return route.fulfill({ json: {
          metrics: { start: prints[0].event_time, end: prints[34].event_time, fees: 20, slippage: 10, buy_volume: 0.68,
            sell_volume: 4e-8, unknown_volume: 0, quoted_ticks: 0, net_return_pct: -0.03, max_drawdown_pct: -0.03 },
          latest: { equity: 99970, stats: { accepted: 35, gaps: 1, duplicate: 0, late: 0 } },
          fills: [{ side: 'buy', time: prints[30].event_time, quantity: 0.27, price: 74187, fee: 20, realized_pnl: null, reason: 'signal', timing: 'tick' }],
        } });
      }
      if (path.endsWith('/quant/depth')) {
        const url = new URL(route.request().url());
        expect(url.searchParams.get('provider')).toBe('coinbase');
        const levels = (direction: number) => Array.from({ length: 10 }, (_, i) => ({
          price: 81044.8 + direction * (i * 0.55 + 0.01), size: 0.001 * (i + 1) * (direction > 0 ? 1 : 4),
        }));
        const now = new Date().toISOString();
        return route.fulfill({ json: {
          book: { source: 'coinbase', event_time: now, fetched_at: now, quality: 'current', bids: levels(-1), asks: levels(1) },
          quantity: 0.1, spread: 0.02, spread_bps: 0.00247, mid: 81044.8, imbalance: 0.6,
          buy: { filled: 0.055, unfilled: 0.045, complete: false, average_price: null, impact_bps: null },
          sell: { filled: 0.1, unfilled: 0, complete: true, average_price: 81042.634, impact_bps: 0.266 },
        } });
      }
      if (path.endsWith('/quant/screen')) {
        expect(route.request().postDataJSON().symbols).toEqual(['BTC', 'AAPL']);
        return route.fulfill({ json: { ranked: [
          { symbol: 'BTC-USD', source: 'coinbase', price_adjustment: 'unadjusted', holdout_start: time(202), latest: { as_of: time(240), target: 'flat' },
            holdout: { net_return_pct: 4, excess_pct: 2, max_drawdown_pct: -3.2, sharpe: null } },
        ], excluded: [{ symbol: 'AAPL', reason: 'history' }] } });
      }
      if (path.endsWith('/quant/research')) {
        liveStudies++;
        const request = route.request().postDataJSON();
        if (request.symbol === 'INVALID') return route.fulfill({ status: 422, json: {} });
        return route.fulfill({ json: fixture(request.symbol, request.plan.strategy) });
      }
      if (path.endsWith('/quant/news')) return route.fulfill({ status: 503, json: {} });
      return route.fulfill({ json: { items: [], tasks: [], total: 0, page: 1 } });
    });
    await page.goto('/backtest');
    await page.getByRole('button', { name: zh ? '策略实验室' : 'Strategy lab', exact: true }).click();
    await expect(page.getByRole('heading', { name: 'BTC-USD', exact: true })).toBeVisible();
    const slider = page.getByRole('slider');
    await expect(slider).toBeVisible();
    await expect(page.getByText('+12.65%', { exact: true }).first()).toBeVisible();
    await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
    await expect(page.getByText(zh ? /coinbase · 未复权/ : /coinbase · Unadjusted/)).toBeVisible();
    expect(quotes).toBe(0);
    await page.getByRole('button', { name: zh ? '跟踪报价' : 'Track quote' }).click();
    const quote = page.getByRole('region', { name: zh ? '最新报价' : 'Latest quote' });
    await expect(quote).toContainText('80,914.32 USD');
    await expect(quote).toContainText('13,024.60 BTC');
    await expect(quote).toContainText('80,914.33');
    await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
    await page.screenshot({ path: testInfo.outputPath('quant-lab.png'), fullPage: true });
    await page.getByRole('button', { name: zh ? '停止跟踪' : 'Stop tracking' }).click();
    await expect(quote).toHaveCount(0);
    expect(quotes).toBe(1);
    await page.getByRole('button', { name: zh ? '获取盘口' : 'Get snapshot' }).click();
    await expect(page.getByText(/0\.0450 BTC/)).toBeVisible();
    await expect(page.getByText('81,042.63')).toBeVisible();
    await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
    await page.evaluate(() => window.scrollTo(0, 0));
    await page.screenshot({ path: testInfo.outputPath('quant-depth.png'), fullPage: true });
    await page.getByRole('button', { name: zh ? '逐笔回放' : 'Replay trades', exact: true }).click();
    await page.getByRole('button', { name: /读取近期成交|Fetch recent trades/ }).click();
    const trades = page.getByRole('region', { name: zh ? '逐笔历史样本' : 'Historical trade sample' });
    await expect(trades).toContainText('0.680000 BTC');
    await expect(trades).toContainText('0.00000004 BTC');
    await expect(trades).toContainText('74,187.00');
    await page.getByLabel(zh ? '模拟延迟 · ms' : 'Latency · ms').fill('300');
    await page.getByRole('button', { name: zh ? '原样本复算' : 'Replay same sample' }).click();
    await expect(trades).toContainText('300 ms');
    const tradeFile = page.waitForEvent('download');
    await page.getByRole('button', { name: zh ? '导出逐笔' : 'Export trades' }).click();
    const tradeDownload = await tradeFile;
    expect(tradeDownload.suggestedFilename()).toBe('dsa-ticks.json');
    const tradeInput = page.locator(zh ? 'input[type=file][aria-label="导入逐笔"]' : 'input[type=file][aria-label="Import trades"]');
    await tradeInput.setInputFiles(await tradeDownload.path());
    await expect.poll(() => delays).toEqual([100, 300, 300]);
    await expect(trades).toBeVisible();
    expect(tapeReads).toBe(1);
    await trades.getByText(zh ? '逐笔模拟成交明细' : 'Paper fill details').click();
    await expect(trades.getByText('2025-01-01 00:00:30.000 UTC', { exact: true }).first()).toBeVisible();
    await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
    await page.screenshot({ path: testInfo.outputPath('quant-trades.png'), fullPage: true });
    const wrongVenue = {
      ticks: [{ ...prints[0], source: 'kraken' }],
      plan: { latency_ms: 100, costs: { allocation_pct: 20, fee_bps: 10, slippage_bps: 5 } },
    };
    await tradeInput.setInputFiles({
      name: 'wrong-venue.json', mimeType: 'application/json', buffer: Buffer.from(JSON.stringify(wrongVenue)),
    });
    await expect(page.getByText(/逐笔回放失败|Replay failed/)).toBeVisible();
    await expect(trades).toHaveCount(0);
    expect(delays).toHaveLength(3);
    await page.getByRole('button', { name: zh ? '退出回放' : 'Exit replay' }).click();
    await page.getByRole('button', { name: zh ? '净值' : 'Equity', exact: true }).click();
    await slider.press('Home');
    await expect(slider).toHaveAttribute('aria-valuenow', '1');
    await slider.press('ArrowRight');
    await expect(slider).toHaveAttribute('aria-valuenow', '2');
    await page.getByRole('button', { name: zh ? '通道突破' : 'Channel breakout', exact: true }).click();
    await expect(page.getByRole('button', { name: zh ? '通道突破' : 'Channel breakout', exact: true })).toBeDisabled();
    await page.getByRole('button', { name: zh ? '检索新闻' : 'Find news' }).click();
    await expect(page.getByText(zh ? '新闻源暂时无法访问' : 'News sources unavailable')).toBeVisible();
    expect(liveStudies).toBe(1);
    expect(replays).toBe(1);
    await page.getByText(zh ? '批量筛选' : 'Batch screen', { exact: true }).click();
    await page.getByLabel(zh ? '标的列表' : 'Symbols').fill('BTC，AAPL');
    await page.getByRole('button', { name: zh ? '开始筛选' : 'Run screen' }).click();
    await expect(page.getByText(zh ? 'AAPL · 历史不完整' : 'AAPL · Incomplete history')).toBeVisible();
    await expect(page.getByRole('button', { name: zh ? '查看回测 BTC-USD' : 'Open study BTC-USD' })).toBeVisible();
    await expect(page.getByText(zh ? /coinbase · 未复权/ : /coinbase · Unadjusted/)).toHaveCount(2);
    const file = page.waitForEvent('download');
    await page.getByRole('button', { name: zh ? '导出样本' : 'Export sample' }).click();
    const download = await file;
    expect(download.suggestedFilename()).toBe('dsa-research.json');
    await page.locator('input[type=file][accept*="json"]').setInputFiles(await download.path());
    await expect(page.getByText(zh ? '历史样本回放' : 'Historical replay', { exact: true })).toBeVisible();
    await expect(page.getByRole('button', { name: zh ? '连接逐笔行情' : 'Connect tape' })).toHaveCount(0);
    expect(liveStudies).toBe(1);
    expect(replays).toBe(2);
    await expect(page.getByRole('button', { name: zh ? '跟踪报价' : 'Track quote' })).toHaveCount(0);
    await page.getByRole('button', { name: zh ? '退出回放' : 'Exit replay' }).click();
    await page.getByLabel(zh ? '标的' : 'Symbol', { exact: true }).fill('INVALID');
    await expect(page.getByRole('heading', { name: 'BTC-USD', exact: true })).toHaveCount(0);
    await page.getByRole('button', { name: zh ? '运行回测' : 'Run study', exact: true }).click();
    await expect(page.getByText(zh ? /暂时无法取得完整行情/ : /Complete data unavailable/)).toBeVisible();
  });
}
