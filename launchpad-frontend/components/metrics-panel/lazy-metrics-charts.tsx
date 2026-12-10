'use client';

import dynamic from 'next/dynamic';
import { useEffect, useRef, useState } from 'react';
import { Skeleton } from '@/components/ui/skeleton';
import type { AppMetricsRange, AppMetricsResponse } from '@/types/application';
import { CHART_HEIGHT } from './constants';

const CHART_COUNT = 5;

function ChartsPlaceholder() {
  return (
    <div className="grid grid-cols-1 gap-3 lg:grid-cols-2" aria-hidden="true">
      {Array.from({ length: CHART_COUNT }).map((_, i) => (
        <div key={i} className="rounded-md border border-border bg-surface-1 p-3">
          <Skeleton className="mb-2 h-4 w-24" />
          <Skeleton style={{ height: CHART_HEIGHT }} className="w-full" />
        </div>
      ))}
    </div>
  );
}

const MetricsCharts = dynamic(() => import('./metrics-charts').then((m) => m.MetricsCharts), {
  ssr: false,
  loading: ChartsPlaceholder,
});

export function LazyMetricsCharts(props: { data: AppMetricsResponse; range: AppMetricsRange }) {
  const ref = useRef<HTMLDivElement>(null);
  const [visible, setVisible] = useState(false);

  useEffect(() => {
    const el = ref.current;
    if (!el || visible) return;
    const io = new IntersectionObserver(
      (entries) => {
        if (entries.some((e) => e.isIntersecting)) setVisible(true);
      },
      { rootMargin: '400px 0px' },
    );
    io.observe(el);
    return () => io.disconnect();
  }, [visible]);

  return <div ref={ref}>{visible ? <MetricsCharts {...props} /> : <ChartsPlaceholder />}</div>;
}
