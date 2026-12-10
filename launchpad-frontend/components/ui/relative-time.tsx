import { formatDistanceToNowStrict } from 'date-fns';

export function RelativeTime({ value, className }: { value: string; className?: string }) {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return null;
  return (
    <time dateTime={date.toISOString()} title={date.toLocaleString()} className={className}>
      {formatDistanceToNowStrict(date, { addSuffix: true })}
    </time>
  );
}
