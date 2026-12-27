import { expect, test } from '@playwright/test';

const time = (i: number) => new Date(Date.UTC(2025, 0, i + 1)).toISOString();
const price = (i: number) => 72000 + 52 * i + 3000 * Math.sin(i / 8) + 1450 * Math.sin(i / 4) + 330 * Math.sin(i * 5);
function fixture(symbol: string, strategy: string) {
  const bars = Array.from({ length: 240 }, (_, i) => ({
    start: time(i), end: time(i + 1), open: price(i), close: price(i + 1),
    high: Math.max(price(i), price(i + 1)) + 380, low: Math.min(price(i), price(i + 1)) - 520,
    volume: 1040 + 500 * Math.sin(i) + 70 * (i % 10),
  }));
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
      source: 'coinbase', quality: 'current', fallback_from: [], bars,
    },
    latest: {
      active_strategy: strategy, as_of: time(240), target: 'long', reason: 'signal',
      factors: { close: price(240), fast_ma: 83021, slow_ma: 81214, momentum_pct: 4.58, atr_14: 1453.26 },
    },
    plan: { strategy, fast: 10, slow: 30, costs: { capital: 100000 } }, results, holdout_start: time(202),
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
    await page.route('**/api/v1/**', route => {
      const path = new URL(route.request().url()).pathname;
      if (path.endsWith('/auth/status')) return route.fulfill({ json: { authEnabled: false, loggedIn: true, setupState: 'disabled' } });
      if (path.endsWith('/backtest/performance')) return route.fulfill({ json: { total_evaluations: 0 } });
      if (path.endsWith('/quant/providers')) return route.fulfill({ json: [
        { id: 'coinbase', intervals: ['1m', '1d'], kind: 'spot', max_bars: 300, streaming: true },
        { id: 'equities', intervals: ['1d'], kind: 'equity', max_bars: 1000, streaming: false },
      ] });
      if (path.endsWith('/quant/research')) {
        const request = route.request().postDataJSON();
        if (request.symbol === 'INVALID') return route.fulfill({ status: 422, json: {} });
        return route.fulfill({ json: fixture(request.symbol, request.plan.strategy) });
      }
      if (path.endsWith('/quant/news')) return route.fulfill({ status: 503, json: {} });
      return route.fulfill({ json: { items: [], tasks: [], total: 0, page: 1 } });
    });
    await page.goto('/backtest');
    await page.getByRole('button', { name: zh ? '策略实验室' : 'Strategy lab', exact: true }).click();
    await expect(page.getByRole('heading', { name: 'BTC-USD' })).toBeVisible();
    const slider = page.getByRole('slider');
    await expect(slider).toBeVisible();
    await expect(page.getByText('+12.65%', { exact: true }).first()).toBeVisible();
    await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
    await page.screenshot({ path: testInfo.outputPath('quant-lab.png'), fullPage: true });
    await page.getByRole('button', { name: zh ? '净值' : 'Equity', exact: true }).click();
    await slider.press('Home');
    await expect(slider).toHaveAttribute('aria-valuenow', '1');
    await slider.press('ArrowRight');
    await expect(slider).toHaveAttribute('aria-valuenow', '2');
    await page.getByRole('button', { name: zh ? '通道突破' : 'Channel breakout', exact: true }).click();
    await expect(page.getByRole('button', { name: zh ? '通道突破' : 'Channel breakout', exact: true })).toBeDisabled();
    await page.getByRole('button', { name: zh ? '检索新闻' : 'Find news' }).click();
    await expect(page.getByText(zh ? '新闻源暂时无法访问' : 'News sources unavailable')).toBeVisible();
    await page.getByLabel(zh ? '标的' : 'Symbol', { exact: true }).fill('INVALID');
    await expect(page.getByRole('heading', { name: 'BTC-USD' })).toHaveCount(0);
    await page.getByRole('button', { name: zh ? '运行回测' : 'Run study', exact: true }).click();
    await expect(page.getByText(zh ? /暂时无法取得完整行情/ : /Complete data unavailable/)).toBeVisible();
  });
}
