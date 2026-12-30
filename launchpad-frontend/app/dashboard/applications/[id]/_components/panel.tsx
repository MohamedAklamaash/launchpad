export function Panel({ id, title, aside, children, className }: { id?: string; title: string; aside?: React.ReactNode; children: React.ReactNode; className?: string }) {
  return (
    <section id={id} className={`scroll-mt-20 overflow-hidden rounded-lg border border-border bg-card ${className ?? ''}`}>
      <div className="flex min-h-10 items-center justify-between gap-3 border-b border-border px-4 py-2">
        <h2 className="text-sm font-medium text-foreground">{title}</h2>
        {aside}
      </div>
      <div className="p-4">{children}</div>
    </section>
  );
}
