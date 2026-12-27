import type { ReactNode } from 'react';

interface ResultRow {
  id: string;
  active?: boolean;
  cells: ReactNode[];
}

/** Keep the same dataset and focus targets when rows reflow into label/value pairs. */
export function ResultTable({ labels, rows, label }: { labels: string[]; rows: ResultRow[]; label: string }) {
  return (
    <table className="block w-full text-sm tabular-nums sm:table sm:whitespace-nowrap sm:text-right">
      <caption className="sr-only">{label}</caption>
      <thead className="sr-only sm:not-sr-only sm:table-header-group">
        <tr>{labels.map((name, i) => (
          <th key={name} scope="col" className={`px-3 py-2 text-xs font-medium text-secondary-text ${i === 0 ? 'text-left' : ''}`}>{name}</th>
        ))}</tr>
      </thead>
      <tbody className="block sm:table-row-group">
        {rows.map(row => (
          <tr key={row.id} className={`grid grid-cols-2 gap-x-4 gap-y-2 border-b border-border/70 p-3 sm:table-row sm:p-0 ${row.active ? 'bg-primary/5' : 'hover:bg-muted/60'}`}>
            {row.cells.map((cell, i) => (
              <td key={labels[i]} className={`min-w-0 break-words sm:px-3 sm:py-2.5 ${i === 0 ? 'col-span-2 text-left font-medium' : ''}`}>
                {i > 0 && <span aria-hidden className="mb-0.5 block text-xs text-secondary-text sm:hidden">{labels[i]}</span>}
                {cell}
              </td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  );
}
