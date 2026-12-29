/** Decorative brand motif. No scales or live prices. */
export function ChartIllustration({ className }: { className: string }) {
  return (
    <svg viewBox="0 0 240 96" aria-hidden="true" className={className}>
      <g stroke="currentColor" opacity=".14" strokeDasharray="3 4">
        <path d="M8 20h224M8 48h224M8 76h224M44 4v88M82 4v88M120 4v88M158 4v88M196 4v88" />
      </g>
      <g stroke="currentColor" strokeWidth="1.6" strokeLinecap="round">
        {[[44,63,14],[63,56,19],[82,69,10],[101,49,22],[120,41,12],[139,48,14],[158,33,19],[177,37,14],[196,24,16]].map(([x, y, height], index) => (
          <g key={x} opacity={index % 3 === 2 ? 0.5 : 1}>
            <path d={`M${x} ${y - height / 2 - 6}v${height + 12}`} />
            <rect x={x - 4} y={y - height / 2} width="8" height={height} rx="1.5" fill={index % 3 === 2 ? 'hsl(var(--card))' : 'currentColor'} />
          </g>
        ))}
      </g>
    </svg>
  );
}
