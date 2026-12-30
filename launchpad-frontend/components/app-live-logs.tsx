'use client';

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { PolicyRefreshDialog } from '@/components/policy-refresh-dialog';
import { AlertTriangle, ChevronDown, Lock, ScrollText } from 'lucide-react';
import { applicationApi } from '@/lib/api/applications';
import { connectSSE, SSEConnection } from '@/lib/sse';
import { RuntimeLogContainer, RuntimeLogEvent } from '@/types/application';
import { ComputeType } from '@/types/infrastructure';
import {
  BUFFER_CAP,
  LIVE_POLL_MS,
  MAX_BACKOFF_MS,
  MAX_LIVE_DRAINS,
  SCROLL_BOTTOM_THRESHOLD,
} from '@/components/live-logs/constants';
import { describeError } from '@/components/live-logs/describe-error';
import { copyLogs, downloadLogs } from '@/components/live-logs/export-logs';
import { LogToolbar } from '@/components/live-logs/log-toolbar';
import { LogViewer } from '@/components/live-logs/log-viewer';
import { LogError, SeqEvent } from '@/components/live-logs/types';

interface Props {
  appId: string;
  infraId: string;
  computeType?: ComputeType;
  cloudProvider?: string | null;
  /** False until the application has been deployed: nothing to read yet, so nothing is requested. */
  deployed?: boolean;
}

export function AppLiveLogs({ appId, infraId, computeType, cloudProvider, deployed = true }: Props) {
  const [container, setContainer] = useState<RuntimeLogContainer>('app');
  const [minutes, setMinutes] = useState(15);
  const [previous, setPrevious] = useState(false);
  const [live, setLive] = useState(false);
  const [events, setEvents] = useState<SeqEvent[]>([]);
  const [nextCursor, setNextCursor] = useState<string | null>(null);
  const [truncated, setTruncated] = useState(false);
  const [loading, setLoading] = useState(false);
  const [hasLoaded, setHasLoaded] = useState(false);
  const [error, setError] = useState<LogError | null>(null);
  const [filter, setFilter] = useState('');
  const [atBottom, setAtBottom] = useState(true);
  const [newSinceScroll, setNewSinceScroll] = useState(0);
  const [refreshDialog, setRefreshDialog] = useState<{ open: boolean }>({ open: false });
  const [sseActive, setSseActive] = useState(true);

  const seqRef = useRef(0);
  const seenKeysRef = useRef<Set<string>>(new Set());
  const atBottomRef = useRef(true);
  const inFlightRef = useRef(false);
  const backoffRef = useRef(LIVE_POLL_MS);
  const scrollRef = useRef<HTMLDivElement>(null);
  const liveTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const sseLastEventIdRef = useRef<string | undefined>(undefined);

  const resetQuery = useCallback(() => {
    setEvents([]);
    setNextCursor(null);
    setTruncated(false);
    setError(null);
    setHasLoaded(false);
    setNewSinceScroll(0);
    seenKeysRef.current = new Set();
    seqRef.current = 0;
    atBottomRef.current = true;
    setAtBottom(true);
    sseLastEventIdRef.current = undefined;
    setSseActive(true);
  }, []);

  const ingest = useCallback((newEvents: RuntimeLogEvent[]) => {
    if (newEvents.length === 0) return;
    const seen = seenKeysRef.current;
    const appended: SeqEvent[] = [];
    for (const ev of newEvents) {
      const key = `${ev.timestamp}|${ev.message}`;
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

  const fetchLogs = useCallback(async (cursor?: string) => {
    setLoading(true);
    setError(null);
    try {
      const data = await applicationApi.logs(appId, cursor
        ? { container, cursor, previous: previous || undefined }
        : { container, minutes, previous: previous || undefined });
      ingest(data.events);
      setNextCursor(data.next_cursor);
      setTruncated(data.truncated);
      setHasLoaded(true);
    } catch (e: unknown) {
      const info = describeError(e);
      if (info.status === 400 && cursor) setNextCursor(null);
      if (info.policyRefresh) setRefreshDialog({ open: true });
      setError(info);
    } finally {
      setLoading(false);
    }
  }, [appId, container, minutes, previous, ingest]);

  const fetchLiveTick = useCallback(async () => {
    if (inFlightRef.current) return;
    inFlightRef.current = true;
    try {
      const data = await applicationApi.logs(appId, { container, minutes: 1, previous: previous || undefined });
      backoffRef.current = LIVE_POLL_MS;
      ingest(data.events);
      setTruncated(data.truncated);
      setHasLoaded(true);
      setError(null);

      let cursor = data.next_cursor;
      let drains = 0;
      while (cursor && drains < MAX_LIVE_DRAINS) {
        const more = await applicationApi.logs(appId, { container, cursor, previous: previous || undefined });
        ingest(more.events);
        setTruncated(more.truncated);
        cursor = more.next_cursor;
        drains += 1;
      }
    } catch (e: unknown) {
      const info = describeError(e);
      if (info.status === 429) {
        const retryMs = info.retryAfterSeconds ? info.retryAfterSeconds * 1000 : LIVE_POLL_MS * 2;
        backoffRef.current = Math.min(MAX_BACKOFF_MS, Math.max(LIVE_POLL_MS, retryMs));
      }
      if (info.policyRefresh) {
        setRefreshDialog({ open: true });
        setLive(false);
      } else if (info.status === 403 || info.status === 404 || info.status === 409) {
        setLive(false);
      }
      setError(info);
    } finally {
      inFlightRef.current = false;
    }
  }, [appId, container, previous, ingest]);

  const usingSSE = sseActive && !previous;

  const autoLoadedRef = useRef(false);
  useEffect(() => {
    if (!deployed || live || hasLoaded || loading || error || autoLoadedRef.current) return;
    autoLoadedRef.current = true;
    fetchLogs().finally(() => {
      autoLoadedRef.current = false;
    });
  }, [deployed, live, hasLoaded, loading, error, fetchLogs]);

  useEffect(() => {
    if (!live || usingSSE) return;
    let cancelled = false;
    backoffRef.current = LIVE_POLL_MS;

    const tick = () => {
      if (cancelled) return;
      const run = document.visibilityState === 'hidden' ? Promise.resolve() : fetchLiveTick();
      run.finally(() => {
        if (!cancelled) liveTimerRef.current = setTimeout(tick, backoffRef.current);
      });
    };
    liveTimerRef.current = setTimeout(tick, 0);
    return () => {
      cancelled = true;
      if (liveTimerRef.current) clearTimeout(liveTimerRef.current);
    };
  }, [live, usingSSE, fetchLiveTick]);

  useEffect(() => {
    if (!live || !usingSSE) return;
    let cancelled = false;
    let connection: SSEConnection | null = null;

    const open = () => {
      if (cancelled) return;
      if (document.visibilityState === 'hidden') {
        connection = null;
        return;
      }
      setHasLoaded(true);
      connection = connectSSE(
        `/api/applications/${appId}/logs/stream`,
        { container },
        {
          onEvent: (data, eventType, id) => {
            if (id) sseLastEventIdRef.current = id;
            if (eventType !== 'message') return;
            const payload = data as { events?: RuntimeLogEvent[] };
            if (!payload.events) return;
            ingest(payload.events);
            setError(null);
          },
          onEnd: (reason) => {
            if (cancelled) return;
            if (reason === 'max_duration') {
              open();
              return;
            }
            setSseActive(false);
          },
          onFallback: () => {
            if (!cancelled) setSseActive(false);
          },
        },
        sseLastEventIdRef.current,
      );
    };

    const handleVisibility = () => {
      if (cancelled) return;
      if (document.visibilityState === 'hidden') {
        connection?.close();
        connection = null;
      } else if (!connection) {
        open();
      }
    };

    open();
    document.addEventListener('visibilitychange', handleVisibility);
    return () => {
      cancelled = true;
      document.removeEventListener('visibilitychange', handleVisibility);
      connection?.close();
    };
  }, [live, usingSSE, appId, container, ingest]);

  const handleContainerChange = (value: RuntimeLogContainer) => {
    if (value === container) return;
    setContainer(value);
    resetQuery();
  };

  const handleMinutesChange = (value: number) => {
    if (value === minutes) return;
    setMinutes(value);
    resetQuery();
  };

  const handlePreviousChange = (checked: boolean) => {
    setPrevious(checked);
    resetQuery();
  };

  const toggleLive = () => {
    setLive((prev) => {
      if (!prev) resetQuery();
      return !prev;
    });
  };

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

  useEffect(() => {
    if (atBottomRef.current && scrollRef.current) {
      scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
    }
  }, [events]);

  useEffect(() => () => setEvents([]), []);

  const filterLower = filter.trim().toLowerCase();
  const visibleEvents = useMemo(
    () => (filterLower ? events.filter((e) => e.message.toLowerCase().includes(filterLower)) : events),
    [events, filterLower],
  );

  const copyVisible = () => copyLogs(visibleEvents);

  const downloadVisible = () => downloadLogs(visibleEvents, `${appId}-${container}-logs.log`);

  const isForbidden = error?.status === 403;

  return (
    <div className="overflow-hidden rounded-lg border border-border bg-card">
      <div className="flex items-center justify-between gap-3 border-b border-border px-4 py-2.5">
        <div className="flex items-center gap-2">
          <ScrollText className="size-3.5 text-muted-foreground" />
          <h2 className="text-sm font-medium text-foreground">Live logs</h2>
        </div>
        {hasLoaded && !isForbidden && (
          <span className="data tabular text-muted-foreground">
            {filterLower ? `${visibleEvents.length} / ${events.length}` : events.length} lines
          </span>
        )}
      </div>

      {isForbidden ? (
        <div className="m-4 flex items-center gap-2.5 rounded-md border border-border bg-surface-1 px-3 py-3">
          <Lock className="size-3.5 text-muted-foreground shrink-0" />
          <p className="text-xs text-muted-foreground">{error.message}</p>
        </div>
      ) : (
        <div className="p-4">
          <div className="overflow-hidden rounded-md border border-border bg-surface-1">
            <LogToolbar
              container={container}
              onContainerChange={handleContainerChange}
              minutes={minutes}
              onMinutesChange={handleMinutesChange}
              live={live}
              computeType={computeType}
              previous={previous}
              onPreviousChange={handlePreviousChange}
              filter={filter}
              onFilterChange={setFilter}
              hasEvents={events.length > 0}
              onCopy={copyVisible}
              onDownload={downloadVisible}
              onToggleLive={toggleLive}
              loading={loading}
              hasLoaded={hasLoaded}
              onRefresh={() => {
                resetQuery();
                fetchLogs();
              }}
            />

            {error && (
              <div className="flex items-start gap-2 border-b border-destructive/30 bg-destructive-soft px-3 py-2">
                <AlertTriangle className="mt-0.5 size-3.5 shrink-0 text-destructive" />
                <p className="text-xs text-foreground">{error.message}</p>
              </div>
            )}

            {!hasLoaded && !error && events.length === 0 && (
              <p className="px-3 py-8 text-center text-xs text-muted-foreground">
                {loading ? 'Fetching logs…' : deployed ? 'Preparing logs…' : 'Logs appear here once the application is deployed.'}
              </p>
            )}

            {hasLoaded && !error && events.length === 0 && (
              <p className="px-3 py-8 text-center text-xs text-muted-foreground">{live
                  ? 'Waiting for new log lines. Container logs can take up to a minute to appear.'
                  : `No log lines in the last ${minutes} minutes. Container logs can take up to a minute to appear.`}
              </p>
            )}

            {events.length > 0 && (
              <LogViewer
                scrollRef={scrollRef}
                onScroll={handleScroll}
                events={visibleEvents}
                filter={filter}
                filterLower={filterLower}
                atBottom={atBottom}
                newSinceScroll={newSinceScroll}
                onJumpToLatest={jumpToLatest}
              />
            )}
          </div>

          {truncated && (
            <p className="mt-2 text-xs text-warning">Output truncated, narrow the time window for full coverage.</p>
          )}
          {!live && nextCursor && (
            <button
              type="button"
              onClick={() => fetchLogs(nextCursor)}
              disabled={loading}
              className="mt-2 flex items-center gap-1 rounded-sm text-xs font-medium text-muted-foreground transition-colors hover:text-foreground disabled:opacity-40"
            >
              <ChevronDown className="size-3" /> Load more
            </button>
          )}
        </div>
      )}

      <PolicyRefreshDialog
        open={refreshDialog.open}
        onOpenChange={(open) => setRefreshDialog({ open })}
        infraId={infraId}
        cloudProvider={cloudProvider}
      />
    </div>
  );
}
