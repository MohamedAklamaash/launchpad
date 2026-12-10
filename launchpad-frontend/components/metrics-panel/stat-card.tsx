export function StatCard({ label, value, unavailable }: { label: string; value: string; unavailable?: boolean }) {
  return (
    <div className="rounded-md border border-border bg-surface-1 px-3 py-2.5">
      <p className="mb-1 text-xs text-muted-foreground">{label}</p>
      <p className={`font-display text-xl font-semibold tabular-nums ${unavailable ? 'text-muted-foreground' : 'text-foreground'}`}>{value}</p>
    </div>
  );
}
