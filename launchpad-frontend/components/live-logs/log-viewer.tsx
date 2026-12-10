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
        className="bg-surface-1 border border-border rounded-lg p-3 max-h-96 overflow-y-auto font-mono text-xs leading-relaxed"
      >
        {events.length === 0 ? (
          <p className="text-muted-foreground">No lines match &ldquo;{filter}&rdquo;.</p>
        ) : (
          events.map((event) => (
            <div key={event.seq} className={`whitespace-pre-wrap break-all ${levelClass(event.message)}`}>
              <span className="text-muted-foreground">{formatTimestamp(event.timestamp)}</span>{' '}
              {highlightAll(event.message, filterLower)}
            </div>
          ))
        )}
      </div>

      {!atBottom && (
        <button
          type="button"
          onClick={onJumpToLatest}
          className="absolute bottom-3 right-3 flex items-center gap-1.5 rounded-full bg-brand text-primary-foreground px-3 py-1.5 text-xs font-medium shadow-popover hover:opacity-90 transition-opacity"
        >
          <ArrowDownToLine className="size-3" />
          Jump to latest{newSinceScroll > 0 ? ` (${newSinceScroll})` : ''}
        </button>
      )}
    </div>
  );
}
