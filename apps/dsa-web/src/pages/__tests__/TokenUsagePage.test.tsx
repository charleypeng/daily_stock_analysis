import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter } from 'react-router-dom';
import { UiLanguageProvider } from '../../contexts/UiLanguageContext';
import TokenUsagePage from '../TokenUsagePage';

const { get } = vi.hoisted(() => ({
  get: vi.fn(),
}));

vi.mock('../../api/index', () => ({
  default: { get },
}));

const dashboardResponse = {
  period: 'month',
  from_date: '2026-06-01',
  to_date: '2026-06-11',
  total_calls: 3,
  total_prompt_tokens: 120,
  total_completion_tokens: 280,
  total_tokens: 400,
  by_call_type: [
    {
      call_type: 'analysis',
      calls: 2,
      prompt_tokens: 100,
      completion_tokens: 200,
      total_tokens: 300,
    },
    {
      call_type: 'agent',
      calls: 1,
      prompt_tokens: 20,
      completion_tokens: 80,
      total_tokens: 100,
    },
  ],
  by_model: [
    {
      model: 'openai/gpt-test',
      calls: 2,
      prompt_tokens: 100,
      completion_tokens: 200,
      total_tokens: 300,
      max_total_tokens: 240,
    },
    {
      model: 'custom-router',
      calls: 1,
      prompt_tokens: 20,
      completion_tokens: 80,
      total_tokens: 100,
      max_total_tokens: 100,
    },
  ],
  recent_calls: [
    {
      id: 1,
      called_at: '2026-06-11T09:30:00',
      call_type: 'analysis',
      model: 'openai/gpt-test',
      stock_code: '600519',
      prompt_tokens: 40,
      completion_tokens: 200,
      total_tokens: 240,
    },
  ],
};

function makeDashboardResponse(overrides: Partial<typeof dashboardResponse> = {}) {
  return {
    ...dashboardResponse,
    ...overrides,
  };
}

function createDeferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((promiseResolve, promiseReject) => {
    resolve = promiseResolve;
    reject = promiseReject;
  });
  return { promise, resolve, reject };
}

function renderPage(path = '/usage') {
  return render(
    <UiLanguageProvider>
      <MemoryRouter initialEntries={[path]}><TokenUsagePage /></MemoryRouter>
    </UiLanguageProvider>
  );
}

beforeEach(() => {
  window.localStorage.clear();
  window.localStorage.setItem('dsa.uiLanguage', 'zh');
  vi.clearAllMocks();
  get.mockResolvedValue({ data: dashboardResponse });
});

describe('TokenUsagePage', () => {
  it('opens the full task history from a receipt without showing stale totals and can clear the filter', async () => {
    const traceId = 'a'.repeat(32);
    const pending = createDeferred<{ data: typeof dashboardResponse }>();
    get.mockResolvedValueOnce({ data: { ...dashboardResponse, recent_calls: [{
      ...dashboardResponse.recent_calls[0], trace_id: traceId, gateway_route_id: '731',
    }] } }).mockReturnValueOnce(pending.promise);
    renderPage();
    const link = await screen.findByRole('link', { name: '任务 aaaaaaaa' });
    expect(link).toHaveAttribute('href', `/usage?trace_id=${traceId}`);
    expect(screen.getByText('网关路由 #731')).toBeInTheDocument();
    fireEvent.click(link);
    await screen.findByText(`任务 ${traceId}`);
    expect(screen.queryByText('400')).toBeNull();
    expect(get).toHaveBeenLastCalledWith('/api/v1/usage/dashboard', {
      params: { period: 'all', limit: 50, trace_id: traceId },
    });
    fireEvent.click(screen.getByRole('link', { name: '查看全部任务' }));
    await screen.findByText('400');
    expect(get).toHaveBeenLastCalledWith('/api/v1/usage/dashboard', { params: { period: 'month', limit: 50 } });
    await act(async () => pending.resolve({ data: makeDashboardResponse({ total_tokens: 999 }) }));
    expect(screen.queryByText('999')).toBeNull();
  });

  it.each(['invalid', '', 'a'.repeat(32) + '&trace_id=' + 'b'.repeat(32)])(
    'does not fall back to unrelated totals for an invalid filter %s', (filter) => {
      renderPage('/usage?trace_id=' + filter);
      expect(screen.getByRole('alert')).toHaveTextContent('任务编号无效');
      expect(get).not.toHaveBeenCalled();
    },
  );

  it('renders token summary, model breakdowns, and recent calls from the dashboard API shape', async () => {
    renderPage();

    expect(await screen.findByRole('heading', { name: 'Token 用量监控' })).toBeInTheDocument();
    expect(await screen.findByText('400')).toBeInTheDocument();
    expect(screen.getAllByText('openai/gpt-test')).toHaveLength(2);
    expect(screen.getAllByText('个股分析')).toHaveLength(2);
    expect(screen.getByText(/600519/)).toBeInTheDocument();
    expect(get).toHaveBeenCalledWith('/api/v1/usage/dashboard', {
      params: { period: 'month', limit: 50 },
    });
  });

  it('renders English copy when the UI language is English', async () => {
    window.localStorage.setItem('dsa.uiLanguage', 'en');

    renderPage();

    expect(await screen.findByRole('heading', { name: 'Token usage' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Today' })).toBeInTheDocument();
    await waitFor(() => expect(screen.getAllByText('Stock analysis')).toHaveLength(2));
    expect(screen.getByText('Latest 50 LLM token audit records.')).toBeInTheDocument();
    expect(screen.queryByText('Token 用量监控')).not.toBeInTheDocument();
  });

  it('renders localized labels for screening, vision, and agent_analysis call types in zh and en', async () => {
    get.mockResolvedValue({
      data: makeDashboardResponse({
        by_call_type: [
          { call_type: 'screening', calls: 2, prompt_tokens: 50, completion_tokens: 30, total_tokens: 80 },
          { call_type: 'vision', calls: 1, prompt_tokens: 40, completion_tokens: 10, total_tokens: 50 },
          { call_type: 'agent_analysis', calls: 1, prompt_tokens: 60, completion_tokens: 90, total_tokens: 150 },
        ],
        recent_calls: [
          {
            id: 11,
            called_at: '2026-06-11T10:00:00',
            call_type: 'screening',
            model: 'openai/gpt-test',
            stock_code: '',
            prompt_tokens: 50,
            completion_tokens: 30,
            total_tokens: 80,
          },
          {
            id: 12,
            called_at: '2026-06-11T10:05:00',
            call_type: 'vision',
            model: 'openai/gpt-test',
            stock_code: '',
            prompt_tokens: 40,
            completion_tokens: 10,
            total_tokens: 50,
          },
        ],
      }),
    });

    const { unmount } = renderPage();
    expect(await screen.findAllByText('智能选股')).toHaveLength(2);
    expect(screen.getAllByText('图片识别')).toHaveLength(2);
    expect(screen.getByText('Agent 分析')).toBeInTheDocument();
    unmount();

    window.localStorage.setItem('dsa.uiLanguage', 'en');
    renderPage();
    expect(await screen.findAllByText('Stock screening')).toHaveLength(2);
    expect(screen.getAllByText('Vision extraction')).toHaveLength(2);
    expect(screen.getByText('Agent analysis')).toBeInTheDocument();
  });

  it('keeps the newest period data when dashboard requests resolve out of order', async () => {
    const monthRequest = createDeferred<{ data: typeof dashboardResponse }>();
    const todayRequest = createDeferred<{ data: typeof dashboardResponse }>();
    const todayResponse = makeDashboardResponse({
      period: 'today',
      from_date: '2026-06-15',
      to_date: '2026-06-15',
      total_calls: 9,
      total_prompt_tokens: 700,
      total_completion_tokens: 200,
      total_tokens: 900,
      by_call_type: [
        {
          call_type: 'analysis',
          calls: 9,
          prompt_tokens: 700,
          completion_tokens: 200,
          total_tokens: 900,
        },
      ],
      by_model: [
        {
          model: 'openai/gpt-test',
          calls: 9,
          prompt_tokens: 700,
          completion_tokens: 200,
          total_tokens: 900,
          max_total_tokens: 300,
        },
      ],
      recent_calls: [],
    });

    get.mockImplementation((_url, config) => {
      const period = config?.params?.period;
      if (period === 'month') {
        return monthRequest.promise;
      }
      if (period === 'today') {
        return todayRequest.promise;
      }
      return Promise.resolve({ data: dashboardResponse });
    });

    renderPage();

    await waitFor(() => {
      expect(get).toHaveBeenCalledWith('/api/v1/usage/dashboard', {
        params: { period: 'month', limit: 50 },
      });
    });

    fireEvent.click(screen.getByRole('button', { name: '今日' }));

    await waitFor(() => {
      expect(get).toHaveBeenLastCalledWith('/api/v1/usage/dashboard', {
        params: { period: 'today', limit: 50 },
      });
    });

    await act(async () => {
      todayRequest.resolve({ data: todayResponse });
    });

    const total = (await screen.findByText('总 tokens')).closest('[data-slot="card"]');
    expect(total).toHaveTextContent('900');

    await act(async () => {
      monthRequest.resolve({ data: dashboardResponse });
    });

    await waitFor(() => {
      expect(screen.getByText('总 tokens').closest('[data-slot="card"]')).toHaveTextContent('900');
    });
    expect(screen.queryByText('400')).not.toBeInTheDocument();
  });

  it('keeps unknown charges separate from zero and shows the recorded route', async () => {
    get.mockResolvedValueOnce({ data: {
      ...dashboardResponse,
      unpriced_calls: 1,
      reported_cost_usd: null,
      by_model: [
        { ...dashboardResponse.by_model[0], reported_cost_usd: 0.000012 },
        { ...dashboardResponse.by_model[1], reported_cost_usd: null },
      ],
      recent_calls: [{ ...dashboardResponse.recent_calls[0], route_model: 'research', reported_cost_usd: 0 }],
    } });
    renderPage();
    expect(await screen.findByText('1 次调用未计价')).toBeInTheDocument();
    expect(screen.getByText('已报费用 · USD').closest('[data-slot="card"]')).toHaveTextContent('—');
    expect(screen.getByRole('table', { name: '模型用量' })).toHaveTextContent('$0.000012');
    const recent = screen.getByRole('table', { name: '最近调用' });
    expect(recent).toHaveTextContent('$0.00');
    expect(recent).toHaveTextContent('路由模型 research');
  });

  it('shows a complete explicitly priced total without rounding it to zero', async () => {
    get.mockResolvedValueOnce({ data: { ...dashboardResponse, unpriced_calls: 0, reported_cost_usd: 0.000001 } });
    renderPage();
    expect(await screen.findByText('$0.000001')).toBeInTheDocument();
  });

  it('reloads dashboard when period changes', async () => {
    renderPage();

    await screen.findByRole('heading', { name: 'Token 用量监控' });
    fireEvent.click(screen.getByRole('button', { name: '今日' }));

    await waitFor(() => {
      expect(get).toHaveBeenLastCalledWith('/api/v1/usage/dashboard', {
        params: { period: 'today', limit: 50 },
      });
    });
  });
});
