import { expect, test, type Locator } from '@playwright/test';

const report = {
  id: 1, stock_code: '600519', stock_name: '测试标的', report_language: 'zh', report_type: 'detailed',
  query_id: 'research-layout', created_at: '2026-11-20T10:00:00Z', current_price: 100, change_pct: 1.35,
};

test.beforeEach(async ({ context }) => {
  await context.route('**/api/v1/**', async route => {
    const url = new URL(route.request().url());
    switch (url.pathname) {
      case '/api/v1/auth/status':
        return route.fulfill({ json: { authEnabled: false, loggedIn: true, setupState: 'no_password' } });
      case '/api/v1/system/config/setup/status':
        return route.fulfill({ json: { is_complete: true, checks: [], required_missing_keys: [] } });
      case '/api/v1/agent/skills':
        return route.fulfill({ json: { skills: [{ id: 'trend', name: '趋势跟踪', description: '按趋势筛选' }] } });
      case '/api/v1/history':
        return route.fulfill({ json: {
          items: url.searchParams.get('report_type') === 'market_review' ? [] : [report],
          total: 1, page: 1, limit: 20,
        } });
      case '/api/v1/history/1':
        return route.fulfill({ json: {
          meta: report,
          summary: { sentiment_score: 76, analysis_summary: '测试摘要', operation_advice: '持有' },
          strategy: { ideal_buy: '95', secondary_buy: '90', stop_loss: '85', take_profit: '110' },
        } });
      default:
        return route.fulfill({ json: { skills: [], items: [], tasks: [], accounts: [], total: 0 } });
    }
  });
});

async function expectWithinScreen(control: Locator) {
  await expect(control).toBeVisible();
  await expect.poll(() => control.evaluate(node => {
    const rect = node.getBoundingClientRect();
    return rect.left >= 0 && rect.right <= window.innerWidth && rect.bottom <= window.innerHeight;
  })).toBe(true);
}

test('research workspace preserves color semantics, keyboard access and preferences', async ({ page, context }) => {
  await page.setViewportSize({ width: 1280, height: 720 });
  await page.emulateMedia({ colorScheme: 'light' });
  await page.goto('/');
  const root = page.locator('html');
  const priceChange = page.getByText('+1.35%', { exact: true }).first();
  await expect(root).toHaveClass(/dark/);
  // On a cold Vite server the lazy report route may still be compiling after the shell is visible.
  await expect(page.getByRole('heading', { name: '测试标的', exact: true })).toBeVisible({ timeout: 15_000 });
  await expect(page.getByRole('meter')).toHaveAttribute('aria-valuenow', '76');
  await expectWithinScreen(page.getByTestId('report-price-scale'));
  await expectWithinScreen(page.getByText('+10.00%'));
  await page.setViewportSize({ width: 1024, height: 720 });
  await expectWithinScreen(page.getByTestId('report-price-scale'));
  await expectWithinScreen(page.getByText('-15.00%'));
  await expectWithinScreen(page.getByText('+10.00%'));
  await page.setViewportSize({ width: 1280, height: 720 });
  const initialColor = await priceChange.evaluate(node => getComputedStyle(node).color);
  const theme = page.getByRole('button', { name: '切换主题' });
  await theme.press('Enter');
  await expect(page.getByRole('menuitemradio', { name: '钴蓝' })).toBeChecked();
  await page.keyboard.press('Escape');
  await expect(theme).toBeFocused();
  await theme.click();
  await page.getByRole('menuitemradio', { name: '紫罗兰' }).click();
  await expect(root).toHaveAttribute('data-palette', 'violet');
  await expect(priceChange).toHaveCSS('color', initialColor);
  await theme.click();
  await page.getByRole('menuitemradio', { name: '跟随系统' }).click();
  await expect(root).toHaveClass(/light/);
  await page.emulateMedia({ colorScheme: 'dark' });
  await expect(root).toHaveClass(/dark/);

  await page.getByRole('button', { name: '折叠侧边栏' }).click();
  const portfolio = page.getByRole('link', { name: '持仓', exact: true });
  await portfolio.focus();
  await expect(page.getByRole('tooltip')).toHaveText('持仓');
  await page.reload();
  await expect(page.getByRole('button', { name: '展开侧边栏' })).toBeVisible();
  await expect(root).toHaveAttribute('data-palette', 'violet');
  await theme.click();
  await expect(page.getByRole('menuitemradio', { name: '跟随系统' })).toBeChecked();
  await page.keyboard.press('Escape');

  const other = await context.newPage();
  await other.goto('/');
  await other.getByRole('button', { name: '切换主题' }).click();
  await other.getByRole('menuitemradio', { name: '青绿' }).click();
  await expect(root).toHaveAttribute('data-palette', 'jade');
  await other.close();
});

for (const [width, language] of [[320, 'en'], [390, 'zh']] as const) {
  test(`research controls stay on screen at ${width}px (${language})`, async ({ page }) => {
    await page.setViewportSize({ width, height: 844 });
    await page.addInitScript(lang => localStorage.setItem('dsa.uiLanguage', lang), language);
    await page.goto('/');
    const strategies = page.locator('#strategy-menu-button');
    await strategies.click();
    await expectWithinScreen(page.getByRole('menu'));
    await page.keyboard.press('Escape');
    await expect(strategies).toBeFocused();
    const region = page.getByRole('button', { name: /选择大盘复盘市场|Select market review regions/ });
    await region.click();
    await expectWithinScreen(page.getByRole('dialog'));
    await page.keyboard.press('Escape');
    await expect(region).toBeFocused();
    await page.getByRole('button', { name: /切换主题|Toggle theme/ }).click();
    await expectWithinScreen(page.getByRole('menu'));
    await page.getByRole('menuitemradio', { name: /琥珀|Amber/ }).click();
    await expect(page.locator('html')).toHaveAttribute('data-palette', 'amber');
    const input = page.getByLabel(/输入股票代码或名称|Enter a stock code or name/);
    await input.fill('600519');
    await expectWithinScreen(page.getByRole('listbox'));
    await expect(page.getByRole('listbox').getByText('600519', { exact: true })).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  });
}
