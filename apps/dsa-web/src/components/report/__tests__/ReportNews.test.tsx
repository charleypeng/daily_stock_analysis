import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { historyApi } from '../../../api/history';
import { ReportNews } from '../ReportNews';

const citation = {
  evidenceId: 'news:sample',
  canonicalId: 'sh600519',
  title: '600519 合成公告',
  url: 'https://www.sse.com.cn/news/1',
  source: 'www.sse.com.cn',
  publishedAt: '2026-12-24T10:30:00+08:00',
  retrievedAt: '2026-12-24T03:12:18.131000+00:00',
  pageVerified: true,
};

vi.mock('../../../api/history', () => ({
  historyApi: {
    getNews: vi.fn(),
  },
}));

describe('ReportNews', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('keeps analysis citations separate from refreshed related news and removes duplicate links', async () => {
    vi.mocked(historyApi.getNews)
      .mockResolvedValueOnce({
        total: 1,
        items: [{ title: '重复链接', url: citation.url + '#fragment', snippet: 'duplicate' }],
      })
      .mockResolvedValueOnce({
        total: 1,
        items: [{ title: '补充资讯', url: 'https://example.org/extra', snippet: 'newer' }],
      });
    render(<ReportNews recordId={1} citations={[citation]} />);
    expect(await screen.findByText('暂无其他相关资讯')).toBeVisible();
    expect(screen.queryByText('重复链接')).toBeNull();
    const source = screen.getByRole('link', { name: citation.title });
    expect(source).toHaveAttribute('href', citation.url);
    expect(source).toHaveAttribute('rel', 'noopener noreferrer');
    expect(screen.getByText('www.sse.com.cn')).toBeVisible();
    expect(screen.getByText('发布 2026-12-24 02:30 UTC')).toBeVisible();
    expect(screen.getByText('已核对网页')).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: '刷新' }));
    expect(await screen.findByText('补充资讯')).toBeVisible();
    expect(source).toBeVisible();
  });

  it('shows retrieval time for undated search hits without a history id and rejects unsafe links', () => {
    const undated = { ...citation, publishedAt: null, pageVerified: false };
    const { rerender } = render(
      <ReportNews language="en" citations={[undated, { ...citation, title: 'Unsafe', url: 'javascript:alert(1)' }]} />,
    );
    expect(screen.getByText('Retrieved 2026-12-24 03:12 UTC')).toBeVisible();
    expect(screen.getByText('Search result only')).toBeVisible();
    expect(screen.queryByText('Unsafe')).toBeNull();
    expect(historyApi.getNews).not.toHaveBeenCalled();
    rerender(<ReportNews language="ko" citations={[{ ...citation, publishedAt: '2026-12-24' }]} />);
    expect(screen.getByText('게시 2026-12-24')).toBeVisible();
    expect(screen.getByText('웹페이지 확인')).toBeVisible();
    rerender(<ReportNews language="ko" />);
    expect(screen.queryByText(citation.title)).toBeNull();
  });

  it('renders news items and refreshes with preserved subpanel styling', async () => {
    vi.mocked(historyApi.getNews).mockResolvedValue({
      total: 1,
      items: [
        {
          title: '茅台发布最新经营数据',
          snippet: '公司披露季度经营情况，市场关注度提升。',
          url: 'https://example.com/news',
        },
      ],
    });

    const { container } = render(<ReportNews recordId={1} />);

    expect(await screen.findByText('茅台发布最新经营数据')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: '跳转' })).toHaveAttribute('href', 'https://example.com/news');
    expect(screen.getByText('参考阅读')).toBeVisible();
    expect(screen.getByText('这里也可能包含分析后补查或历史匹配的资讯。本次分析收到了哪些数据，请看下方运行状态。')).toBeVisible();
    expect(container.querySelector('.home-panel-card')).toBeTruthy();
    expect(container.querySelector('.home-subpanel')).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: '刷新' }));

    await waitFor(() => {
      expect(historyApi.getNews).toHaveBeenCalledTimes(2);
    });
  });

  it('renders the empty state when no news exists', async () => {
    vi.mocked(historyApi.getNews).mockResolvedValue({
      total: 0,
      items: [],
    });

    render(<ReportNews recordId={1} />);

    expect(await screen.findByText('暂无相关资讯')).toBeInTheDocument();
    expect(screen.getByText('可稍后刷新以获取最新资讯。')).toBeInTheDocument();
  });

  it('localizes the empty state description for english reports', async () => {
    vi.mocked(historyApi.getNews).mockResolvedValue({
      total: 0,
      items: [],
    });

    render(<ReportNews recordId={1} language="en" />);

    expect(await screen.findByText('No related news')).toBeInTheDocument();
    expect(screen.getByText('Refresh later to check for the latest updates.')).toBeInTheDocument();
    expect(screen.getByText('Further reading')).toBeVisible();
  });

  it('renders the error state and supports retry', async () => {
    vi.mocked(historyApi.getNews)
      .mockRejectedValueOnce(new Error('network failed'))
      .mockResolvedValueOnce({
        total: 1,
        items: [
          {
            title: '重试成功',
            snippet: '第二次请求成功返回。',
            url: 'https://example.com/retry',
          },
        ],
      });

    render(<ReportNews recordId={1} />);

    expect(await screen.findByRole('alert')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: '重试' }));

    expect(await screen.findByText('重试成功')).toBeInTheDocument();
  });

  it('ignores stale resolved news responses after switching recordId', async () => {
    let resolveFirst!: (value: { total: number; items: Array<{ title: string; snippet: string; url: string }> }) => void;
    let resolveSecond!: (value: { total: number; items: Array<{ title: string; snippet: string; url: string }> }) => void;

    vi.mocked(historyApi.getNews)
      .mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            resolveFirst = resolve;
          }),
      )
      .mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            resolveSecond = resolve;
          }),
      );

    const { rerender } = render(<ReportNews recordId={1} />);
    rerender(<ReportNews recordId={2} />);

    resolveSecond({
      total: 1,
      items: [{ title: '当前报告新闻B', snippet: 'B内容', url: 'https://example.com/b' }],
    });
    expect(await screen.findByText('当前报告新闻B')).toBeInTheDocument();

    resolveFirst({
      total: 1,
      items: [{ title: '过期报告新闻A', snippet: 'A内容', url: 'https://example.com/a' }],
    });

    await waitFor(() => {
      expect(screen.getByText('当前报告新闻B')).toBeInTheDocument();
      expect(screen.queryByText('过期报告新闻A')).not.toBeInTheDocument();
    });
  });

  it('ignores stale rejected news requests after switching recordId', async () => {
    let rejectFirst!: (reason?: unknown) => void;

    vi.mocked(historyApi.getNews)
      .mockImplementationOnce(
        () =>
          new Promise((_, reject) => {
            rejectFirst = reject;
          }),
      )
      .mockResolvedValueOnce({
        total: 1,
        items: [{ title: '正常新闻B', snippet: 'B内容', url: 'https://example.com/b' }],
      });

    const { rerender } = render(<ReportNews recordId={1} />);
    rerender(<ReportNews recordId={2} />);

    expect(await screen.findByText('正常新闻B')).toBeInTheDocument();

    rejectFirst(new Error('stale request failed'));

    await waitFor(() => {
      expect(screen.getByText('正常新闻B')).toBeInTheDocument();
      expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    });
  });
});
