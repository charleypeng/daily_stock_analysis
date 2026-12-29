import { expect, test } from '@playwright/test';

const headline = '后续补充的参考资讯';
const delivered = '找到 3 条新闻，已将筛选后的摘要直接交给生成结论的 AI 分析';

test('history keeps later headlines separate from the evidence used by the run', async ({ page }, testInfo) => {
  const record = {
    id: 1, stock_code: 'EXAMPLE', stock_name: '示例公司', query_id: 'example',
    report_type: 'detailed', report_language: 'zh', created_at: new Date().toISOString(),
  };
  const overview = {
    pack_version: '1', subject: { code: 'EXAMPLE' }, warnings: [], metadata: {},
    counts: { available: 1, missing: 1, not_supported: 0, fallback: 0, stale: 0, estimated: 0, partial: 0, fetch_failed: 0 },
    blocks: [
      { key: 'quote', label: '行情', status: 'available', source: 'Quote', warnings: [], missing_reasons: [] },
      { key: 'news', label: '新闻', status: 'missing', warnings: [], missing_reasons: [] },
    ],
  };
  await page.addInitScript(() => localStorage.setItem('dsa.uiLanguage', 'zh'));
  await page.route('**/api/v1/**', async (route) => {
    const url = new URL(route.request().url());
    switch (url.pathname) {
      case '/api/v1/auth/status':
        return route.fulfill({ json: { authEnabled: false, loggedIn: true, setupState: 'no_password' } });
      case '/api/v1/system/config/setup/status':
        return route.fulfill({ json: { ready: true, checks: [] } });
      case '/api/v1/history': {
        const items = url.searchParams.get('report_type') === 'market_review' ? [] : [record];
        return route.fulfill({ json: { items, total: items.length, page: 1, limit: 20 } });
      }
      case '/api/v1/history/1':
        return route.fulfill({ json: {
          meta: record, summary: { sentiment_score: 50 }, details: { analysis_context_pack_overview: overview },
        } });
      case '/api/v1/history/1/news':
        return route.fulfill({ json: {
          items: [{ title: headline, url: 'https://example.org/related', snippet: '补查结果仅供参考。' }], total: 1,
        } });
      case '/api/v1/history/1/diagnostics':
        return route.fulfill({ json: {
          status: 'ok', status_label: '正常', reason: '本次分析已完成', stock_code: record.stock_code,
          components: {
            realtime_quote: { key: 'realtime_quote', label: '实时行情', status: 'ok', message: '已获取最新价格' },
            news: {
              key: 'news', label: '新闻检索', status: 'ok', message: delivered,
              details: { analysis_input_status: 'missing', evidence_scope: 'agent', record_count: 3 },
            },
            notification: { key: 'notification', label: '通知', status: 'not_configured', message: '未配置推送' },
          },
        } });
      default:
        return route.fulfill({ json: { items: [], accounts: [], tasks: [], skills: [], total: 0 } });
    }
  });

  await page.goto('/');
  await expect(page.getByText(headline)).toBeVisible({ timeout: 15_000 });
  await expect(page.getByText('参考阅读')).toBeVisible();
  const panel = page.getByTestId('run-diagnostics');
  await expect(panel).toHaveCount(1);
  await expect(panel.getByText(delivered, { exact: true })).not.toBeVisible();
  await panel.getByText('运行状态', { exact: true }).click();
  await expect(panel.getByText(delivered, { exact: true })).toBeVisible();
  await expect(panel.getByText('新闻检索', { exact: true })).toHaveCount(1);
  await expect(panel.getByText(headline)).toHaveCount(0);
  for (const width of [1440, 390]) {
    await page.setViewportSize({ width, height: 900 });
    await panel.scrollIntoViewIfNeeded();
    expect(await panel.evaluate(el => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(1);
    const path = testInfo.outputPath(`news-evidence-${width}.png`);
    await panel.screenshot({ path, animations: 'disabled' });
    await testInfo.attach(`News evidence at ${width}px`, { path, contentType: 'image/png' });
  }
});
