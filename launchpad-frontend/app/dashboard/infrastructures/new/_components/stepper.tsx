import { Check } from 'lucide-react';
import { cn } from '@/lib/utils';

export function Stepper({ titles, current, gate, onSelect }: { titles: readonly string[]; current: number; gate: number; onSelect: (i: number) => void }) {
  return (
    <ol className="flex items-center" aria-label="Steps">
      {titles.map((title, i) => {
        const state = i < current ? 'done' : i === current ? 'active' : 'todo';
        const reachable = i <= gate;
        return (
          <li key={title} aria-current={state === 'active' ? 'step' : undefined} className={cn('flex items-center', i < titles.length - 1 && 'flex-1')}>
            <button
              type="button"
              onClick={() => reachable && onSelect(i)}
              disabled={!reachable}
              className="flex items-center gap-2 rounded-md text-left outline-none focus-visible:ring-2 focus-visible:ring-ring/60 disabled:cursor-not-allowed"
            >
              <span
                aria-hidden="true"
                className={cn(
                  'flex size-5 shrink-0 items-center justify-center rounded-full border text-[11px] font-medium tabular-nums',
                  state === 'done' && 'border-brand bg-brand text-background',
                  state === 'active' && 'border-brand text-brand',
                  state === 'todo' && 'border-border text-muted-foreground',
                )}
              >
                {state === 'done' ? <Check className="size-3" /> : i + 1}
              </span>
              <span className={cn('text-xs', state === 'todo' ? 'text-muted-foreground' : 'text-foreground', state !== 'active' && 'max-sm:sr-only')}><span className="sr-only">Step {i + 1}: </span>{title}</span>
            </button>
            {i < titles.length - 1 && <span className={cn('mx-3 h-px flex-1', i < current ? 'bg-brand' : 'bg-border')} />}
          </li>
        );
      })}
    </ol>
  );
}
