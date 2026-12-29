import { useUiLanguage } from '../../contexts/UiLanguageContext';
import { PORTFOLIO_TEXT } from '../../locales/featureText';
import type { DecisionSignalItem } from '../../types/decisionSignals';
import { getPnlToneClass } from '../../utils/format';
import {
  formatPositionMoney, formatPositionNumber, formatPositionPrice, formatSignedPct,
  getPositionKey, getPositionPriceLabel, hasPositionPrice, type FlatPosition,
} from '../../utils/portfolioFormat';
import { Button } from '../common';
import { PortfolioSignalSummary } from '../decision-signals/DecisionSignalDisplay';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '../ui/table';

interface PositionTableProps {
  positions: FlatPosition[];
  signals: ReadonlyMap<string, DecisionSignalItem>;
  signalsLoading: boolean;
  pending: Readonly<Record<string, boolean>>;
  onAnalyze: (position: FlatPosition) => void;
}

export function PositionTable({ positions, signals, signalsLoading, pending, onAnalyze }: PositionTableProps) {
  const { language, t } = useUiLanguage();
  const text = PORTFOLIO_TEXT[language];

  return (
    <Table
      aria-label={text.positionsTitle}
      containerClassName="max-h-[min(64dvh,40rem)]"
      className="text-right [&_td]:py-2.5"
    >
      <TableHeader className="sticky top-0 z-20">
        <TableRow>
          <TableHead className="sticky left-0 z-10 pl-4">
            {text.code} <span className="font-normal text-muted-foreground">/ {text.account}</span>
          </TableHead>
          <TableHead className="text-right">{text.lastPrice}</TableHead>
          <TableHead className="text-right">{text.returnPct}</TableHead>
          <TableHead className="text-right">{text.avgCost}</TableHead>
          <TableHead className="text-right">{text.quantity}</TableHead>
          <TableHead className="text-right">{text.marketValue}</TableHead>
          <TableHead className="text-right">{text.unrealizedPnl}</TableHead>
          <TableHead className="text-right">{t('decisionSignals.portfolioColumn')}</TableHead>
          <TableHead className="pr-4 text-right">{text.action}</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {positions.map(row => {
          const key = getPositionKey(row);
          const hasPrice = hasPositionPrice(row);
          const availableReturn = hasPrice && row.unrealizedPnlPct != null;
          return (
            <TableRow key={key}>
              <TableCell className="sticky left-0 z-10 max-w-40 bg-card pl-4 text-left group-hover/row:bg-muted">
                <div className="flex items-baseline gap-1.5">
                  <span className="font-mono font-semibold text-foreground">{row.symbol}</span>
                  <span className="text-[11px] text-muted-foreground">{row.currency}</span>
                </div>
                <div className="truncate text-[11px] text-muted-foreground">{row.accountName}</div>
              </TableCell>
              <TableCell>
                <div className="font-medium">{formatPositionPrice(row)}</div>
                <div className={`text-[11px] ${hasPrice && !row.priceStale ? 'text-muted-foreground' : 'text-warning'}`}>
                  {getPositionPriceLabel(row)}
                </div>
              </TableCell>
              <TableCell className={availableReturn ? getPnlToneClass(row.unrealizedPnlPct) : 'text-secondary'}>
                <span className="font-semibold">{formatSignedPct(availableReturn ? row.unrealizedPnlPct : null)}</span>
              </TableCell>
              <TableCell>{formatPositionNumber(row.avgCost, 'price')}</TableCell>
              <TableCell>{formatPositionNumber(row.quantity, 'quantity')}</TableCell>
              <TableCell className="font-medium">{formatPositionMoney(row.marketValueBase, row)}</TableCell>
              <TableCell className={hasPrice ? getPnlToneClass(row.unrealizedPnlBase) : 'text-secondary'}>
                {formatPositionMoney(row.unrealizedPnlBase, row)}
              </TableCell>
              <TableCell className="whitespace-normal">
                <PortfolioSignalSummary item={signals.get(key)} loading={signalsLoading} />
              </TableCell>
              <TableCell className="pr-4">
                <Button
                  size="xsm"
                  variant="home-action-ai"
                  onClick={() => onAnalyze(row)}
                  disabled={pending[key]}
                >
                  {pending[key] ? text.submitting : text.analyze}
                </Button>
              </TableCell>
            </TableRow>
          );
        })}
      </TableBody>
    </Table>
  );
}
