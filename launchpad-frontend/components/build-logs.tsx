'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import { AlertTriangle, Hammer, Lock } from 'lucide-react';
import { applicationApi } from '@/lib/api/applications';
import { connectSSE, SSEConnection } from '@/lib/sse';
import { BuildLogEvent } from '@/types/application';
import { BUFFER_CAP, LIVE_POLL_MS, MAX_BACKOFF_MS, SCROLL_BOTTOM_THRESHOLD } from '@/components/build-log-parts/constants';
import { describeError } from '@/components/build-log-parts/describe-error';
import { BuildLogViewer } from '@/components/build-log-parts/build-log-viewer';
import { LogError, SeqEvent } from '@/components/build-log-parts/types';

interface Props {
  appId: string;
  deploymentId?: string;
  onFinished?: () => void;
  /** Once the log is complete, scroll to and mark the first error line instead of the end. */
  focusFirstError?: boolean;
}

const ERROR_LINE = /\b(error|fatal|exception|failed)\b/i;

export function BuildLogs({ appId, deploymentId, onFinished, focusFirstError = false }: Props) {
  const [events, setEvents] = useState<SeqEvent[]>([]);
  const [complete, setComplete] = useState(false);
  const [error, setError] = useState<LogError | null>(null);
  const [loading, setLoading] = useState(true);
  const [atBottom, setAtBottom] = useState(true);
  const [newSinceScroll, setNewSinceScroll] = useState(0);
  const [sseActive, setSseActive] = useState(true);

  const seqRef = useRef(0);
  const seenKeysRef = useRef<Set<string>>(new Set());
  const atBottomRef = useRef(true);
  const inFlightRef = useRef(false);
  const cursorRef = useRef<string | null>(null);
  const backoffRef = useRef(LIVE_POLL_MS);
  const scrollRef = useRef<HTMLDivElement>(null);
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const sseLastEventIdRef = useRef<string | undefined>(undefined);

  const ingest = useCallback((newEvents: BuildLogEvent[]) => {
    if (newEvents.length === 0) return;
    const seen = seenKeysRef.current;
    const appended: SeqEvent[] = [];
    for (const ev of newEvents) {
      const key = `${ev.container}|${ev.timestamp}|${ev.message}`;
      if (seen.has(key)) continue;
      seen.add(key);
      appended.push({ ...ev, key, seq: seqRef.current++ });
    }
    if (appended.length === 0) return;
    setEvents((prev) => {
      let merged = prev.concat(appended);
      if (merged.length > BUFFER_CAP) {
        const overflow = merged.length - BUFFER_CAP;
        for (let i = 0; i < overflow; i++) seen.delete(merged[i].key);
        merged = merged.slice(overflow);
      }
      return merged;
    });
    if (!atBottomRef.current) setNewSinceScroll((n) => n + appended.length);
  }, []);

  const fetchTick = useCallback(async () => {
    if (inFlightRef.current) return;
    inFlightRef.current = true;
    try {
      const data = deploymentId
        ? await applicationApi.buildLogs(appId, deploymentId, { cursor: cursorRef.current || undefined })
        : await applicationApi.currentBuildLogs(appId, { cursor: cursorRef.current || undefined });
      backoffRef.current = LIVE_POLL_MS;
      ingest(data.events);
      cursorRef.current = data.next_cursor;
      setComplete(data.complete);
      setError(null);
    } catch (e: unknown) {
      const info = describeError(e);
      if (info.status === 400 && cursorRef.current) {
        cursorRef.current = null;
      }
      if (info.status === 429) {
        backoffRef.current = Math.min(MAX_BACKOFF_MS, backoffRef.current * 2);
      } else if (info.status === 404 && !deploymentId) {
        setComplete(true);
        onFinished?.();
      } else if (info.status === 403 || info.status === 404 || info.status === 409) {
        setComplete(true);
      }
      setError(info);
    } finally {
      setLoading(false);
      inFlightRef.current = false;
    }
  }, [appId, deploymentId, ingest, onFinished]);

  useEffect(() => {
    if (complete || sseActive) return;
    let cancelled = false;
    const tick = () => {
      if (cancelled) return;
      fetchTick().finally(() => {
        if (!cancelled && !complete) timerRef.current = setTimeout(tick, backoffRef.current);
      });
    };
    timerRef.current = setTimeout(tick, 0);
    return () => {
      cancelled = true;
      if (timerRef.current) clearTimeout(timerRef.current);
    };
  }, [complete, sseActive, fetchTick]);

  useEffect(() => {
    if (complete || !sseActive) return;
    let cancelled = false;
    let connection: SSEConnection | null = null;

    const markLoaded = () => setLoading(false);

    const fallBackToPolling = () => {
      if (sseLastEventIdRef.current) cursorRef.current = sseLastEventIdRef.current;
      setSseActive(false);
    };

    const open = () => {
      if (cancelled) return;
      const path = deploymentId
        ? `/api/applications/${appId}/deployments/${deploymentId}/build-logs/stream`
        : `/api/applications/${appId}/build-logs/current/stream`;
      connection = connectSSE(
        path, {},
        {
          onEvent: (data, eventType, id) => {
            if (id) sseLastEventIdRef.current = id;
            markLoaded();
            if (eventType !== 'message') return;
            const payload = data as { events?: BuildLogEvent[] };
            if (payload.events) ingest(payload.events);
            setError(null);
          },
          onEnd: (reason) => {
            markLoaded();
            if (cancelled) return;
            if (reason === 'build_finished') {
              setComplete(true);
              if (!deploymentId) onFinished?.();
              return;
            }
            if (reason === 'max_duration') {
              open();
              return;
            }
            fallBackToPolling();
          },
          onFallback: () => {
            markLoaded();
            if (!cancelled) fallBackToPolling();
          },
        },
        sseLastEventIdRef.current,
      );
    };

    open();
    return () => {
      cancelled = true;
      connection?.close();
    };
  }, [complete, sseActive, appId, deploymentId, ingest, onFinished]);

  const handleScroll = () => {
    const el = scrollRef.current;
    if (!el) return;
    const nearBottom = el.scrollHeight - el.scrollTop - el.clientHeight < SCROLL_BOTTOM_THRESHOLD;
    atBottomRef.current = nearBottom;
    setAtBottom(nearBottom);
    if (nearBottom) setNewSinceScroll(0);
  };

  const jumpToLatest = () => {
    const el = scrollRef.current;
    if (el) el.scrollTop = el.scrollHeight;
    atBottomRef.current = true;
    setAtBottom(true);
    setNewSinceScroll(0);
  };

  const firstErrorSeq = focusFirstError && complete ? events.find((e) => ERROR_LINE.test(e.message))?.seq : undefined;

  useEffect(() => {
    if (firstErrorSeq !== undefined) return;
    if (atBottomRef.current && scrollRef.current) {
      scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
    }
  }, [events, firstErrorSeq]);

  useEffect(() => {
    if (firstErrorSeq === undefined || !scrollRef.current) return;
    const row = scrollRef.current.querySelector<HTMLElement>('[data-first-error]');
    if (!row) return;
    atBottomRef.current = false;
    setAtBottom(false);
    row.scrollIntoView({ block: 'center' });
  }, [firstErrorSeq]);

  useEffect(() => () => setEvents([]), []);

  const isForbidden = error?.status === 403;

  return (
    <div className="overflow-hidden rounded-lg border border-border bg-card">
      <div className="flex items-center justify-between gap-3 border-b border-border px-4 py-2.5">
        <div className="flex items-center gap-2">
          <Hammer className="size-3.5 text-muted-foreground" />
          <h2 className="text-sm font-medium text-foreground">Build logs</h2>
        </div>
        {!loading && events.length > 0 && (
          <span className="data tabular flex items-center gap-1.5 text-muted-foreground">
            {!complete && <span aria-hidden="true" className="size-1.5 rounded-full bg-brand motion-safe:animate-pulse" />}
            {events.length} lines{complete ? '' : ' · live'}
          </span>
        )}
      </div>

      <div className="p-4">
      {isForbidden ? (
        <div className="flex items-center gap-2.5 rounded-md border border-border bg-surface-1 px-3 py-3">
          <Lock className="size-3.5 text-muted-foreground shrink-0" />
          <p className="text-xs text-muted-foreground">{error.message}</p>
        </div>
      ) : (
        <>
          {error && error.status !== 429 && (
            <div className="mb-3 flex items-start gap-2 rounded-md border border-destructive/30 bg-destructive-soft px-3 py-2">
              <AlertTriangle className="mt-0.5 size-3.5 shrink-0 text-destructive" />
              <p className="text-xs text-foreground">{error.message}</p>
            </div>
          )}

          {loading && events.length === 0 && (
            <div className="space-y-2">
              <p className="sr-only">Loading build logs…</p>
              <div className="h-3 w-2/3 animate-pulse rounded-sm bg-muted/80" />
              <div className="h-3 w-1/2 animate-pulse rounded-sm bg-muted/80" />
              <div className="h-3 w-3/5 animate-pulse rounded-sm bg-muted/80" />
            </div>
          )}

          {!loading && events.length === 0 && !error && (
            <p className="text-xs text-muted-foreground">No log output yet.</p>
          )}

          {events.length > 0 && (
            <BuildLogViewer
          highlightSeq={firstErrorSeq}
              scrollRef={scrollRef}
              onScroll={handleScroll}
              events={events}
              atBottom={atBottom}
              newSinceScroll={newSinceScroll}
              onJumpToLatest={jumpToLatest}
            />
          )}
        </>
      )}
      </div>
    </div>
  );
}
