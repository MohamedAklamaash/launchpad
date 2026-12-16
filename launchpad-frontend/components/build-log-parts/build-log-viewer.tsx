'use client';

import { RefObject } from 'react';
import { ArrowDownToLine } from 'lucide-react';
import { SeqEvent } from './types';
import { formatTimestamp, levelClass } from './format';

interface Props {
  scrollRef: RefObject<HTMLDivElement | null>;
  onScroll: () => void;
  events: SeqEvent[];
  atBottom: boolean;
  newSinceScroll: number;
  onJumpToLatest: () => void;
  /** The event to mark as the first error and scroll to. */
  highlightSeq?: number;
}

export function BuildLogViewer({ scrollRef, onScroll, events, atBottom, newSinceScroll, onJumpToLatest, highlightSeq }: Props) {
  return (
    <div className="relative">
      <div
        ref={scrollRef}
        onScroll={onScroll}
        role="log"
        aria-label="Build logs"
        tabIndex={0}
        className="max-h-96 overflow-y-auto rounded-md border border-border bg-surface-1 py-2 font-mono text-xs leading-5"
      >
        {events.map((event) => (
          <div
            key={event.seq}
            data-first-error={event.seq === highlightSeq ? '' : undefined}
            className={event.seq === highlightSeq ? 'flex gap-3 bg-destructive-soft px-3 ring-1 ring-inset ring-destructive/30' : 'flex gap-3 px-3 hover:bg-surface-3/60'}
          >
            <span className="shrink-0 select-none tabular-nums text-muted-foreground">{formatTimestamp(event.timestamp)}</span>
            <span className="min-w-0 flex-1 whitespace-pre-wrap break-all">
              <span className="text-muted-foreground">[{event.container}]</span>{' '}
              <span className={levelClass(event.message)}>{event.message}</span>
            </span>
          </div>
        ))}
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
