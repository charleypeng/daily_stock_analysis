import { useState } from 'react';
import type { LabText } from '../../../locales/quantLab';
import type { PaperFill } from '../../../types/quant';
import { Button } from '../../common';
import { formatQuantity, number, price, tone, utc } from './format';
import { ResultTable } from './ResultTable';

export function FillTable({ fills, text }: { fills: PaperFill[]; text: LabText }) {
  const [all, setAll] = useState(false);
  const rows = [...fills].reverse();
  return (
    <div className="min-w-0">
      <div className="mb-2 flex items-center justify-between gap-3">
        <h3 className="text-sm font-semibold">{text.fills} · {rows.length}</h3>
        {rows.length > 6 && <Button size="sm" variant="ghost" onClick={() => setAll(!all)}>{all ? text.less : text.more}</Button>}
      </div>
      {!rows.length ? <p className="py-2 text-sm text-muted-text">{text.noTrades}</p> : (
        <div className="max-h-96 overflow-auto" tabIndex={0} role="region" aria-label={text.fills}>
          <ResultTable label={text.fills}
            labels={[`${text.time} · UTC`, text.quantity, text.fillPrice, text.fees, text.realized, text.reason]}
            rows={rows.slice(0, all ? undefined : 6).map((fill, i) => ({
              id: `${fill.time}-${i}`,
              cells: [
                `${fill.timing === 'tick' ? fill.time.replace('T', ' ').replace(/Z$/, '') : utc(fill.time)} UTC`,
                <span className={tone(fill.side === 'buy' ? 1 : -1)}>{text[fill.side]} {formatQuantity(fill.quantity, 5)}</span>,
                price(fill.price), number(fill.fee),
                <span className={tone(fill.realizedPnl)}>{number(fill.realizedPnl)}</span>,
                <span>{fill.reason === 'drawdown' ? text.drawdownStop : text[fill.reason]} {fill.timing === 'intrabar' && <span className="text-xs text-muted-text">{text.intrabar}</span>}</span>,
              ],
            }))} />
        </div>
      )}
    </div>
  );
}
