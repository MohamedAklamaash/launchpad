'use client';

import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Copy, Download, RefreshCw, Search } from 'lucide-react';
import { RuntimeLogContainer } from '@/types/application';
import { ComputeType } from '@/types/infrastructure';
import { WINDOW_OPTIONS } from './constants';
import { Segmented } from './segmented';
import { computeKind } from '@/lib/cloud-providers';

interface Props {
  container: RuntimeLogContainer;
  onContainerChange: (value: RuntimeLogContainer) => void;
  minutes: number;
  onMinutesChange: (value: number) => void;
  live: boolean;
  computeType?: ComputeType;
  previous: boolean;
  onPreviousChange: (checked: boolean) => void;
  filter: string;
  onFilterChange: (value: string) => void;
  hasEvents: boolean;
  onCopy: () => void;
  onDownload: () => void;
  onToggleLive: () => void;
  loading: boolean;
  hasLoaded: boolean;
  onRefresh: () => void;
}

export function LogToolbar({
  container,
  onContainerChange,
  minutes,
  onMinutesChange,
  live,
  computeType,
  previous,
  onPreviousChange,
  filter,
  onFilterChange,
  hasEvents,
  onCopy,
  onDownload,
  onToggleLive,
  loading,
  hasLoaded,
  onRefresh,
}: Props) {
  return (
    <div className="flex flex-wrap items-center gap-2 border-b border-border bg-card px-3 py-2">
      <Segmented<RuntimeLogContainer>
        label="Container"
        options={[{ value: 'app', label: 'app' }, { value: 'proxy', label: 'proxy' }]}
        value={container}
        onChange={onContainerChange}
      />

      <Segmented<number>
        label="Time window"
        options={WINDOW_OPTIONS.map((m) => ({ value: m, label: `${m}m` }))}
        value={minutes}
        onChange={onMinutesChange}
        disabled={live}
      />

      {computeType && computeKind(computeType) === 'kubernetes' && (
        <label className="flex items-center gap-1.5 text-xs text-muted-foreground select-none cursor-pointer">
          <input
            type="checkbox"
            checked={previous}
            onChange={(e) => onPreviousChange(e.target.checked)}
            className="accent-brand"
          />
          Previous instance
        </label>
      )}

      <div className="relative">
        <Search className="size-3 text-muted-foreground absolute left-2 top-1/2 -translate-y-1/2" />
        <Input
          value={filter}
          onChange={(e) => onFilterChange(e.target.value)}
          placeholder="Filter…"
          className="h-7 w-36 pl-6 text-xs font-mono"
        />
      </div>

      <div className="ml-auto flex items-center gap-2">
        {hasEvents && (
          <>
            <button onClick={onCopy} title="Copy visible logs" className="rounded-sm p-1 text-muted-foreground outline-none transition-colors hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring/60">
              <Copy className="size-3.5" />
            </button>
            <button onClick={onDownload} title="Download visible logs" className="rounded-sm p-1 text-muted-foreground outline-none transition-colors hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring/60">
              <Download className="size-3.5" />
            </button>
          </>
        )}
        <Button size="sm" variant={live ? 'default' : 'outline'} className="h-7 gap-1.5" onClick={onToggleLive}>
          <span className={`w-1.5 h-1.5 rounded-full ${live ? 'bg-current animate-pulse' : 'bg-muted-foreground'}`} />
          Live
        </Button>
        {!live && (
          <Button
            size="sm"
            variant="outline"
            className="h-7 gap-1.5"
            disabled={loading}
            onClick={onRefresh}
          >
            <RefreshCw className={`size-3 ${loading ? 'animate-spin' : ''}`} />
            {hasLoaded ? 'Refresh' : 'Load logs'}
          </Button>
        )}
      </div>
    </div>
  );
}
