import { useCallback, useEffect, useRef, useState } from 'react';
import { ChartCandlestick, Download, ListFilter, Play, SlidersHorizontal, Upload, X } from 'lucide-react';
import { quantApi, researchPlan } from '../../../api/quant';
import { useUiLanguage } from '../../../contexts/UiLanguageContext';
import { QUANT_TEXT } from '../../../locales/quantLab';
import type { Feed, Interval, ResearchRun, ResearchSample, Strategy, StudyInput } from '../../../types/quant';
import { Button, Card, Input, Select, Tooltip } from '../../common';
import { BatchScreen } from './BatchScreen';
import { downloadSample, readSample, settingsFromStudy } from './sample';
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
  const [panel, setPanel] = useState<'settings' | 'screen'>();
  const [providers, setProviders] = useState<Feed[]>([]);
  const [runResult, setResult] = useState<ResearchRun>();
  const [imported, setImported] = useState<ResearchSample>();
  const fileInput = useRef<HTMLInputElement>(null);
  const study = runResult?.study;
  const [error, setError] = useState<'error' | 'invalid' | 'sampleError'>();
  const [running, setRunning] = useState(true);
  const pending = useRef<AbortController | null>(null);
  const kind = isBitcoin(input.symbol) ? 'spot' : 'equity';
  const localFeeds = providers.filter(feed => feed.kind === kind);
  const choices = localFeeds.filter(feed => input.provider === 'auto' || feed.id === input.provider);
  const intervals = Array.from(new Set(choices.flatMap(f => f.intervals)));
  const cap = Math.max(0, ...choices.map(f => f.maxBars)) || 1000;

  const run = useCallback(async (next: StudyInput, sample?: ResearchSample) => {
    pending.current?.abort();
    const controller = new AbortController();
    pending.current = controller;
    setResult(undefined);
    if (next.fast >= next.slow || next.limit < Math.max(next.slow, 20) + 81) {
      setError('invalid');
      setRunning(false);
      return;
    }
    setRunning(true);
    setError(undefined);
    try {
      const result = sample
        ? await quantApi.replay({ history: sample.history, plan: researchPlan(next) }, controller.signal)
        : await quantApi.research({ ...next, symbol: next.symbol.trim() }, controller.signal);
      if (!controller.signal.aborted) setResult(result);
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
      if (!controller.signal.aborted) {
        setRunning(false);
        setError('error');
      }
    });
    return () => {
      controller.abort();
      pending.current?.abort();
    };
  }, [run]);

  async function importFile(file: File) {
    pending.current?.abort();
    const request = new AbortController();
    pending.current = request;
    setRunning(true);
    setError(undefined);
    setResult(undefined);
    try {
      const sample = await readSample(file);
      if (request.signal.aborted) return;
      const result = await quantApi.replay(sample, request.signal);
      if (request.signal.aborted) return;
      setInput(settingsFromStudy(result.study));
      setImported(result.sample);
      setPanel(undefined);
      setResult(result);
    } catch {
      if (!request.signal.aborted) setError('sampleError');
    } finally {
      if (!request.signal.aborted) setRunning(false);
    }
  }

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
    setResult(undefined);
  }

  return (
    <div className="grid min-w-0 grid-cols-1 gap-4 px-1 pb-5 sm:px-2">
      <Card padding="sm" className="min-w-0">
        {imported && <div className="mb-3 flex items-center justify-between gap-2 rounded-md bg-muted px-3 py-2 text-sm">
          <span>{text.sampleMode}</span>
          <Button type="button" variant="ghost" size="sm" disabled={running} onClick={() => {
            setImported(undefined);
            setInput(defaults);
            setResult(undefined);
            setError(undefined);
          }}>
            <X size={14} />{text.exitSample}
          </Button>
        </div>}
        <form onSubmit={e => { e.preventDefault(); void run(input, imported); }}>
          <fieldset disabled={running} className="grid min-w-0 grid-cols-2 items-end gap-3 sm:grid-cols-3 xl:grid-cols-[1fr_1fr_0.8fr_0.9fr_1.5fr_auto]">
            <Input label={text.symbol} disabled={!!imported} required maxLength={24} value={input.symbol} autoComplete="off" spellCheck={false}
              onChange={e => change({ symbol: e.target.value.toUpperCase() })} />
            <Select label={text.provider} disabled={!!imported || running} value={input.provider} onChange={provider => change({ provider })}
              options={imported ? [{ value: input.provider, label: input.provider }] : [{ value: 'auto', label: text.auto }, ...localFeeds.map(f => ({ value: f.id, label: f.id === 'equities' ? text.equities : name(f.id) }))]} />
            <Select label={text.interval} disabled={!!imported || running} value={input.interval} onChange={value => change({ interval: value as Interval })}
              options={(imported ? [input.interval] : intervals.length ? intervals : ['1d']).map(value => ({ value, label: value }))} />
            <Input label={text.bars} disabled={!!imported} type="number" min={101} max={cap} required value={input.limit || ''}
              onChange={e => change({ limit: Number(e.target.value) })} />
            <Select label={text.strategy} disabled={running} value={input.strategy} onChange={value => change({ strategy: value as Strategy })}
              options={strategies.map(value => ({ value, label: text[value] }))} />
            <Button type="submit" className="h-11" isLoading={running} loadingText={text.running}>
              <Play size={14} />{text.run}
            </Button>
          </fieldset>
          <div className="mt-3 flex flex-wrap items-center gap-x-1 gap-y-1 border-t border-border pt-2">
            <Button type="button" variant="ghost" size="sm" aria-expanded={panel === 'settings'}
              className={panel === 'settings' ? 'bg-muted' : ''}
              onClick={() => setPanel(panel === 'settings' ? undefined : 'settings')}>
              <SlidersHorizontal size={14} />{text.settings}
            </Button>
            <span className="mr-auto hidden whitespace-nowrap text-xs text-secondary-text tabular-nums xl:inline">
              {text.fee} {input.feeBps} bp · {text.slippage} {input.slippageBps} bp
            </span>
            {!imported && <Button type="button" variant="ghost" size="sm" aria-expanded={panel === 'screen'}
              className={panel === 'screen' ? 'bg-muted' : ''}
              onClick={() => setPanel(panel === 'screen' ? undefined : 'screen')}>
              <ListFilter size={14} />{text.screen}
            </Button>}
            <input type="file" accept=".json,application/json" hidden ref={fileInput} onChange={event => {
              const file = event.target.files?.[0];
              event.target.value = '';
              if (file) void importFile(file);
            }} />
            <Tooltip content={text.sampleHelp}>
              <Button type="button" variant="ghost" size="sm" disabled={running} onClick={() => fileInput.current?.click()}>
                <Upload size={14} />{text.importSample}
              </Button>
            </Tooltip>
            {runResult && <Button type="button" variant="ghost" size="sm" disabled={running} onClick={() => downloadSample(runResult.sample)}>
              <Download size={14} />{text.exportSample}
            </Button>}
          </div>
          {panel === 'settings' && (
            <fieldset disabled={running} className="mt-3 grid grid-cols-2 gap-3 border-t border-border pt-3 md:grid-cols-4">
              {(Object.keys(ranges) as Param[]).map(key => {
                const [min, max, step] = ranges[key];
                return <Input key={key} label={text[key]} type="number" min={min} max={max} step={step} required
                  value={Number.isNaN(input[key]) ? '' : input[key]} onChange={e => change({ [key]: e.target.valueAsNumber })} />;
              })}
            </fieldset>
          )}
        </form>
        {imported && <p className="mt-2 text-xs text-secondary-text">{text.sampleHelp}</p>}
        {!imported && panel === 'screen' && <BatchScreen key={JSON.stringify(input)} input={input} text={text} disabled={running}
          open={symbol => {
            const next: StudyInput = { ...input, symbol, provider: 'auto', interval: '1d' };
            setPanel(undefined);
            setInput(next);
            void run(next);
          }}
        />}
      </Card>
      {error && <p role="alert" className="rounded-xl border border-danger/30 bg-danger/5 p-4 text-sm text-danger">{text[error]}</p>}
      {study && runResult ? <StudyResults study={study} text={text} imported={!!imported}
        quoteProvider={study.history.instrument.kind === 'equity' ? input.provider : study.history.source}
        tradeLimit={imported ? 0 : Math.min(300, providers.find(feed => feed.id === study.history.source)?.maxTrades ?? 0)}
        canStream={!imported && providers.some(feed => feed.streaming && feed.id === study.history.source)}
        canInspectDepth={!imported && providers.some(feed => feed.depth && feed.id === study.history.source)}
        switchStrategy={strategy => {
          const next = { ...input, strategy };
          setInput(next);
          void run(next, runResult.sample);
        }} /> : !error && <Card className="flex min-h-64 flex-col items-center justify-center gap-4 text-center">
          <ChartCandlestick size={32} className={running ? 'animate-pulse text-primary' : 'text-muted-text'} />
          <p role="status" className="text-sm text-secondary-text">{running ? text.running : text.preview}</p>
        </Card>}
    </div>
  );
}
