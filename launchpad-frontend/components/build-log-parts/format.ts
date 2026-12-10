export function formatTimestamp(ts: string): string {
  const d = new Date(ts);
  if (Number.isNaN(d.getTime())) return ts;
  return d.toLocaleTimeString(undefined, { hour12: false, hour: '2-digit', minute: '2-digit', second: '2-digit' });
}

export function levelClass(message: string): string {
  if (/\b(error|fatal|exception|failed)\b/i.test(message)) return 'text-destructive';
  if (/\bwarn(ing)?\b/i.test(message)) return 'text-warning';
  return 'text-foreground/90';
}
