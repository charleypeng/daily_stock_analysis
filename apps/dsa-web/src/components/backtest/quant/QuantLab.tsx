import { useCallback, useEffect, useRef, useState } from 'react';
import { ChartCandlestick, Play, SlidersHorizontal } from 'lucide-react';
import { quantApi } from '../../../api/quant';
import { useUiLanguage } from '../../../contexts/UiLanguageContext';
import { QUANT_TEXT } from '../../../locales/quantLab';
import type { Feed, Interval, QuantStudy, Strategy, StudyInput } from '../../../types/quant';
import { Button, Card, Input, Select } from '../../common';
import { StudyResults } from './StudyResults';

const defaults: StudyInput = {
  symbol: 'BTC-USD', interval: '1d', provider: 'auto', limit: 240, strategy: 'trend',
  fast: 10, slow: 30, capital: 100000, allocationPct: 90, feeBps: 10, slippageBps: 5, stopLossPct: 6, maxDrawdownPct: 15,
};
const strategies: Strategy[] = ['trend', 'breakout', 'reversion', 'momentum', 'walk_forward'];
const ranges = {
  fast: [2, 60, 1], slow: [10, 120, 1], capital: [1, 1e10, 1], allocationPct: [0.1, 100, 0.1],
  feeBps: [0, 500, 0.1], slippageBps: [0, 500, 0.1], stopLossPct: [0.1, 90, 0.1], maxDrawdownPct: [0.1, 95, 0.1],
};
type Param = keyof typeof ranges;
const isBitcoin = (symbol: string) => /^(?:BTC|XBT)(?:[-/]?USD)?$|^比特币$/i.test(symbol.trim());
const name = (value: string) => value.charAt(0).toUpperCase() + value.slice(1);

export default function QuantLab() {
  const { language } = useUiLanguage();
  const text = QUANT_TEXT[language];
  const [input, setInput] = useState(defaults);
  const [providers, setProviders] = useState<Feed[]>([]);
  const [study, setStudy] = useState<QuantStudy>();
  const [error, setError] = useState<'error' | 'invalid'>();
  const [running, setRunning] = useState(false);
  const pending = useRef<AbortController | null>(null);
  const kind = isBitcoin(input.symbol) ? 'spot' : 'equity';
  const localFeeds = providers.filter(feed => feed.kind === kind);
  const choices = localFeeds.filter(feed => input.provider === 'auto' || feed.id === input.provider);
  const intervals = Array.from(new Set(choices.flatMap(f => f.intervals)));
  const cap = Math.max(0, ...choices.map(f => f.maxBars)) || 1000;

  const run = useCallback(async (next: StudyInput) => {
    pending.current?.abort();
    const controller = new AbortController();
    pending.current = controller;
    setStudy(undefined);
    if (next.fast >= next.slow || next.limit < Math.max(next.slow, 20) + 81) {
      setError('invalid');
      setRunning(false);
      return;
    }
    setRunning(true);
    setError(undefined);
    try {
      const result = await quantApi.research({ ...next, symbol: next.symbol.trim() }, controller.signal);
      if (!controller.signal.aborted) setStudy(result);
    } catch {
      if (!controller.signal.aborted) setError('error');
    } finally {
      if (!controller.signal.aborted) setRunning(false);
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    quantApi.providers(controller.signal).then(data => {
      if (!controller.signal.aborted) {
        setProviders(data);
        void run(defaults);
      }
    }).catch(() => {
      if (!controller.signal.aborted) setError('error');
    });
    return () => {
      controller.abort();
      pending.current?.abort();
    };
  }, [run]);

  function change(update: Partial<StudyInput>) {
    setError(undefined);
    const next = { ...input, ...update };
    if (isBitcoin(next.symbol) !== isBitcoin(input.symbol)) {
      next.provider = 'auto';
      next.interval = '1d';
    }
    if (update.provider) {
      const feed = localFeeds.find(item => item.id === next.provider);
      if (feed) {
        if (!feed.intervals.includes(next.interval)) next.interval = feed.intervals[0];
        next.limit = Math.min(next.limit, feed.maxBars);
      }
    }
    setInput(next);
    setStudy(undefined);
  }

  return (
    <div className="grid min-w-0 grid-cols-1 gap-4 px-1 pb-5 sm:px-2">
      <Card padding="sm" className="min-w-0">
        <form onSubmit={e => { e.preventDefault(); void run(input); }}>
          <fieldset disabled={running} className="grid min-w-0 grid-cols-2 items-end gap-3 sm:grid-cols-3 xl:grid-cols-[1fr_1fr_0.8fr_0.9fr_1.5fr_auto]">
            <Input label={text.symbol} required maxLength={24} value={input.symbol} autoComplete="off" spellCheck={false}
              onChange={e => change({ symbol: e.target.value.toUpperCase() })} />
            <Select label={text.provider} value={input.provider} onChange={provider => change({ provider })}
              options={[{ value: 'auto', label: text.auto }, ...localFeeds.map(f => ({ value: f.id, label: f.id === 'equities' ? text.equities : name(f.id) }))]} />
            <Select label={text.interval} value={input.interval} onChange={value => change({ interval: value as Interval })}
              options={(intervals.length ? intervals : ['1d']).map(value => ({ value, label: value }))} />
            <Input label={text.bars} type="number" min={101} max={cap} required value={input.limit || ''}
              onChange={e => change({ limit: Number(e.target.value) })} />
            <Select label={text.strategy} value={input.strategy} onChange={value => change({ strategy: value as Strategy })}
              options={strategies.map(value => ({ value, label: text[value] }))} />
            <Button type="submit" className="h-11" isLoading={running} loadingText={text.running}>
              <Play size={14} />{text.run}
            </Button>
          </fieldset>
          <details className="mt-3">
            <summary className="w-fit cursor-pointer text-xs leading-5 font-medium text-secondary-text hover:text-primary">
              <SlidersHorizontal size={13} className="mr-1.5 inline" />{text.settings}
              <span className="ml-2 inline-block whitespace-nowrap tabular-nums">{text.fee} {input.feeBps} bp · {text.slippage} {input.slippageBps} bp</span>
            </summary>
            <fieldset disabled={running} className="mt-3 grid grid-cols-2 gap-3 border-t border-border pt-3 md:grid-cols-4">
              {(Object.keys(ranges) as Param[]).map(key => {
                const [min, max, step] = ranges[key];
                return <Input key={key} label={text[key]} type="number" min={min} max={max} step={step} required
                  value={Number.isNaN(input[key]) ? '' : input[key]} onChange={e => change({ [key]: e.target.valueAsNumber })} />;
              })}
            </fieldset>
          </details>
        </form>
      </Card>
      {error && <p role="alert" className="rounded-xl border border-danger/30 bg-danger/5 p-4 text-sm text-danger">{text[error]}</p>}
      {study ? <StudyResults study={study} text={text} canStream={providers.some(feed => feed.streaming && feed.id === study.history.source)}
        switchStrategy={strategy => {
          const next = { ...input, strategy };
          setInput(next);
          void run(next);
        }} /> : !error && <Card className="flex min-h-64 flex-col items-center justify-center gap-4 text-center">
          <ChartCandlestick size={32} className={running ? 'animate-pulse text-primary' : 'text-muted-text'} />
          <p role="status" className="text-sm text-secondary-text">{running ? text.running : text.preview}</p>
        </Card>}
    </div>
  );
}
