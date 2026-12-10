export function StatCard({ label, value, unavailable }: { label: string; value: string; unavailable?: boolean }) {
  return (
    <div className="rounded-lg border border-border bg-surface-1 px-3 py-2.5">
      <p className="text-xs text-muted-foreground mb-1">{label}</p>
      <p className={`text-lg font-semibold ${unavailable ? 'text-muted-foreground' : 'text-foreground'}`}>{value}</p>
    </div>
  );
}
