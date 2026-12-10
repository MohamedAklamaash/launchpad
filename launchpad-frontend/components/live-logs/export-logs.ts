import { toast } from 'sonner';
import { SeqEvent } from './types';

function toText(events: SeqEvent[]): string {
  return events.map((e) => `${e.timestamp} ${e.message}`).join('\n');
}

export function copyLogs(events: SeqEvent[]) {
  navigator.clipboard.writeText(toText(events)).then(
    () => toast.success('Logs copied'),
    () => toast.error('Failed to copy logs'),
  );
}

export function downloadLogs(events: SeqEvent[], filename: string) {
  const blob = new Blob([toText(events)], { type: 'text/plain' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}
