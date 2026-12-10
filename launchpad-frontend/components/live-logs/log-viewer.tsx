'use client';

import { RefObject } from 'react';
import { ArrowDownToLine } from 'lucide-react';
import { SeqEvent } from './types';
import { formatTimestamp, highlightAll, levelClass } from './format';

interface Props {
  scrollRef: RefObject<HTMLDivElement | null>;
  onScroll: () => void;
  events: SeqEvent[];
  filter: string;
  filterLower: string;
  atBottom: boolean;
  newSinceScroll: number;
  onJumpToLatest: () => void;
}

export function LogViewer({ scrollRef, onScroll, events, filter, filterLower, atBottom, newSinceScroll, onJumpToLatest }: Props) {
  return (
    <div className="relative">
      <div
        ref={scrollRef}
        onScroll={onScroll}
        role="log"
        aria-label="Runtime logs"
        tabIndex={0}
        className="max-h-96 overflow-y-auto bg-surface-1 py-2 font-mono text-xs leading-5"
      >
        {events.length === 0 ? (
          <p className="px-3 text-muted-foreground">No lines match &ldquo;{filter}&rdquo;.</p>
        ) : (
          events.map((event) => (
            <div key={event.seq} className="flex gap-3 px-3 hover:bg-surface-3/60">
              <span className="shrink-0 select-none tabular-nums text-muted-foreground">{formatTimestamp(event.timestamp)}</span>
              <span className={`min-w-0 flex-1 whitespace-pre-wrap break-all ${levelClass(event.message)}`}>
                {highlightAll(event.message, filterLower)}
              </span>
            </div>
          ))
        )}
      </div>

      {!atBottom && (
        <button
          type="button"
          onClick={onJumpToLatest}
          className="absolute bottom-3 right-3 flex items-center gap-1.5 rounded-full bg-primary px-3 py-1.5 text-xs font-medium text-primary-foreground shadow-popover outline-none transition-opacity hover:opacity-90 focus-visible:ring-2 focus-visible:ring-ring/60"
        >
          <ArrowDownToLine className="size-3" />
          Jump to latest{newSinceScroll > 0 ? ` (${newSinceScroll})` : ''}
        </button>
      )}
    </div>
  );
}
