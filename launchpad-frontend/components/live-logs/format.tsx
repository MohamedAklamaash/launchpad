export function formatTimestamp(ts: string): string {
  const d = new Date(ts);
  if (Number.isNaN(d.getTime())) return ts;
  const time = d.toLocaleTimeString(undefined, { hour12: false, hour: '2-digit', minute: '2-digit', second: '2-digit' });
  return `${time}.${String(d.getMilliseconds()).padStart(3, '0')}`;
}

export function levelClass(message: string): string {
  if (/\b(error|fatal|exception)\b/i.test(message)) return 'text-destructive';
  if (/\bwarn(ing)?\b/i.test(message)) return 'text-warning';
  return 'text-foreground/90';
}

export function highlightAll(text: string, term: string) {
  if (!term) return text;
  const lower = text.toLowerCase();
  const nodes: React.ReactNode[] = [];
  let start = 0;
  let idx = lower.indexOf(term);
  let key = 0;
  while (idx !== -1) {
    if (idx > start) nodes.push(text.slice(start, idx));
    nodes.push(
      <mark key={key++} className="bg-warning/50 text-foreground rounded-sm px-0.5">
        {text.slice(idx, idx + term.length)}
      </mark>,
    );
    start = idx + term.length;
    idx = lower.indexOf(term, start);
  }
  if (start < text.length) nodes.push(text.slice(start));
  return nodes;
}
