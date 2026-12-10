'use client';

import { RefObject } from 'react';
import { ArrowDownToLine } from 'lucide-react';
import { SeqEvent } from './types';
import { formatTimestamp } from './format';

interface Props {
  scrollRef: RefObject<HTMLDivElement | null>;
  onScroll: () => void;
  events: SeqEvent[];
  atBottom: boolean;
  newSinceScroll: number;
  onJumpToLatest: () => void;
}

export function BuildLogViewer({ scrollRef, onScroll, events, atBottom, newSinceScroll, onJumpToLatest }: Props) {
  return (
    <div className="relative">
      <div
        ref={scrollRef}
        onScroll={onScroll}
        role="log"
        aria-label="Build logs"
        tabIndex={0}
        className="bg-surface-1 border border-border rounded-lg p-3 max-h-96 overflow-y-auto font-mono text-xs leading-relaxed"
      >
        {events.map((event) => (
          <div key={event.seq} className="whitespace-pre-wrap break-all text-foreground/90">
            <span className="text-muted-foreground">{formatTimestamp(event.timestamp)}</span>{' '}
            <span className="text-muted-foreground text-xs">[{event.container}]</span>{' '}
            {event.message}
          </div>
        ))}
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
