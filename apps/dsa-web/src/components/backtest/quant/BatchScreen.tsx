import { useEffect, useRef, useState } from 'react';
import { ArrowUpRight } from 'lucide-react';
import { quantApi } from '../../../api/quant';
import type { LabText } from '../../../locales/quantLab';
import type { ScreenResult, StudyInput } from '../../../types/quant';
import { Button, Input } from '../../common';
import { number, pct, tone, utc } from './format';

interface Props {
  text: LabText;
  input: StudyInput;
  disabled: boolean;
  open: (symbol: string) => void;
}

export function BatchScreen({ text, input, disabled, open }: Props) {
  const [symbols, setSymbols] = useState('');
  const [result, setResult] = useState<ScreenResult>();
  const [status, setStatus] = useState<'ready' | 'loading' | 'error'>('ready');
  const pending = useRef<AbortController | null>(null);
  useEffect(() => () => pending.current?.abort(), []);

  async function run() {
    setResult(undefined);
    const codes = symbols.trim().split(/[\s,，]+/).filter(Boolean);
    if (!codes.length || codes.length > 10 || codes.some(code => code.length > 24)) {
      setStatus('error');
      return;
    }
    pending.current?.abort();
    const request = new AbortController();
    pending.current = request;
    setStatus('loading');
    try {
      const next = await quantApi.screen(codes, input, request.signal);
      if (request.signal.aborted) return;
      setResult(next);
      setStatus('ready');
    } catch {
      if (!request.signal.aborted) setStatus('error');
    }
  }

  return (
    <section className="mt-2 min-w-0 border-t border-border text-xs" aria-label={text.screen}>
      <form className="mt-3" onSubmit={e => { e.preventDefault(); void run(); }}>
        <fieldset disabled={disabled || status === 'loading'} className="grid min-w-0 gap-2 sm:grid-cols-[1fr_auto] sm:items-end">
          <Input label={text.symbols} value={symbols} required maxLength={260} autoComplete="off" spellCheck={false}
            placeholder="AAPL, MSFT, BTC-USD"
            onChange={e => { setSymbols(e.target.value); setStatus('ready'); setResult(undefined); }} />
          <Button variant="secondary" type="submit" isLoading={status === 'loading'} loadingText={text.running}>
            {text.screenNow}
          </Button>
        </fieldset>
      </form>
      <p className="mt-2 leading-5 text-secondary-text">{text.screenHint}</p>
      {status === 'error' && <p className="mt-2 text-danger" role="alert">{text.badScreen}</p>}
      {result && (
        <div className="mt-3" role="region" aria-label={text.screen}>
          {result.ranked.map((row, i) => (
            <div key={row.symbol} className="grid grid-cols-2 items-center gap-3 border-t border-border py-3 tabular-nums sm:grid-cols-4 xl:grid-cols-[1fr_1.4fr_1fr_1fr_1fr_1fr]">
              <div>
                <button type="button" className="flex items-center gap-1 text-sm font-semibold text-primary hover:underline"
                  aria-label={`${text.openStudy} ${row.symbol}`} disabled={disabled}
                  onClick={() => open(row.symbol)}>
                  {i + 1}. {row.symbol}<ArrowUpRight size={13} />
                </button>
                <span className="break-words text-secondary-text">{row.source} · {text.adjustment[row.priceAdjustment]} · {text[row.latest.target]}</span>
              </div>
              <div>
                <div className="text-secondary-text">{text.holdoutWindow} · UTC</div>
                <div>{utc(row.holdoutStart).slice(0, 10)} → {utc(row.latest.asOf).slice(0, 10)}</div>
              </div>
              {([
                [text.excess, row.holdout.excessPct], [text.holdout, row.holdout.netReturnPct],
                [text.drawdown, row.holdout.maxDrawdownPct], [text.sharpe, row.holdout.sharpe],
              ] as const).map(([label, value]) => (
                <div key={label} className="xl:text-right">
                  <div className="text-secondary-text">{label}</div>
                  <div className={`text-sm font-semibold ${tone(value)}`}>
                    {label === text.sharpe ? number(value) : pct(value)}
                  </div>
                </div>
              ))}
            </div>
          ))}
          {result.excluded.map(row => <p key={row.symbol} className="mt-2 text-secondary-text">
            {row.symbol} · {text.exclusions[row.reason]}
          </p>)}
        </div>
      )}
    </section>
  );
}
