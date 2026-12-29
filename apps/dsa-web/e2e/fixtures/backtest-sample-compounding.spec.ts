import { expect, test } from '@playwright/test';

for (const { language, scope, method } of [
  { language: 'en', scope: 'All signal samples', method: 'Same-day active long signals are equal-weighted' },
  { language: 'zh', scope: '全部信号样本', method: '同分析日多头信号按等权组合计算当日收益后再跨日复利' },
]) {
  test(`backtest explains same-day equal-weight cohort compounding (${language})`, async ({ page }, testInfo) => {
    await page.addInitScript((value) => localStorage.setItem('dsa.uiLanguage', value), language);
    await page.route('**/api/v1/**', (route) => {
      const { pathname } = new URL(route.request().url());
      if (pathname === '/api/v1/auth/status') {
        return route.fulfill({ json: { authEnabled: false, loggedIn: true, setupState: 'disabled' } });
      }
      if (pathname === '/api/v1/backtest/performance') {
        return route.fulfill({ json: {
          scope: 'overall', eval_window_days: 10, engine_version: 'v1.2', total_evaluations: 2, completed_count: 2,
          win_count: 2, win_rate_pct: 100, advice_breakdown: {},
          quant_metrics: {
            sample_count: 2, active_trade_count: 2, cumulative_return_pct: 10,
            equity_curve: [
              { index: 1, date: '2026-01-02', code: '600519+1', return_pct: 10, equity_pct: 10, outcome: 'win' },
            ],
          },
        } });
      }
      return route.fulfill({ json: { items: [], tasks: [], total: 0, page: 1 } });
    });

    await page.goto('/backtest');
    await expect(page.getByText(scope, { exact: true })).toBeVisible({ timeout: 15_000 });
    await expect(page.getByText(method, { exact: false })).toBeVisible();
    await expect(page.getByText('+10.00%', { exact: true }).first()).toBeVisible();
    await page.screenshot({ path: testInfo.outputPath('sample-compounding.png'), fullPage: true });
  });
}

test('inspect a sliced equity window by pointer, keyboard and touch-sized layout', async ({ page }) => {
  await page.route('**/api/v1/**', route => {
    const { pathname } = new URL(route.request().url());
    if (pathname.endsWith('/auth/status')) {
      return route.fulfill({ json: { authEnabled: false, loggedIn: true, setupState: 'disabled' } });
    }
    if (pathname.endsWith('/backtest/performance')) {
      return route.fulfill({ json: {
        scope: 'overall', engine_version: 'v1.2', total_evaluations: 13, eval_window_days: 10,
        completed_count: 13, advice_breakdown: {}, diagnostics: {},
        quant_metrics: {
          sample_count: 13, active_trade_count: 13, cumulative_return_pct: 5,
          equity_curve: [2.5, -1.5, 5].map((equity_pct, i) => ({
            index: i + 11, date: `2026-03-${11 + i}`, equity_pct,
          })),
        },
      } });
    }
    return route.fulfill({ json: { items: [], tasks: [], total: 0, page: 1 } });
  });
  await page.goto('/backtest');
  const slider = page.getByRole('slider', { name: '逐点查看模拟净值' });
  await expect(slider).toHaveAttribute('aria-valuetext', '2026-03-13 · +5.00%');
  await slider.hover();
  await expect(slider).toHaveAttribute('aria-valuetext', '2026-03-12 · -1.50%');
  await slider.press('Home');
  await expect(slider).toHaveAttribute('aria-valuetext', '2026-03-11 · +2.50%');
  await slider.press('ArrowRight');
  await expect(slider).toHaveAttribute('aria-valuetext', '2026-03-12 · -1.50%');
  await slider.press('Escape');
  await expect(slider).toHaveAttribute('aria-valuetext', '2026-03-13 · +5.00%');
  await page.setViewportSize({ width: 320, height: 800 });
  await expect(slider).toBeVisible();
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
});
