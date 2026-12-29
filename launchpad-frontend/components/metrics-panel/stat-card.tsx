export function StatCard({ label, value, unavailable, title }: { label: string; value: string; unavailable?: boolean; title?: string }) {
  return (
    <div className="rounded-md border border-border bg-surface-1 px-3 py-2.5" title={title}>
      <p className="mb-1 text-xs text-muted-foreground">{label}</p>
      <p className={`font-display text-xl font-semibold tabular-nums ${unavailable ? 'text-muted-foreground' : 'text-foreground'}`}>{value}</p>
      {unavailable && title && <p className="mt-1 line-clamp-2 text-2xs text-muted-foreground">{title}</p>}
    </div>
  );
}
