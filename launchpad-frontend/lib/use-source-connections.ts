'use client';

import { useCallback, useEffect, useState } from 'react';
import { sourcesApi, type SourceConnection } from '@/lib/api/sources';

export function useSourceConnections() {
  const [connections, setConnections] = useState<SourceConnection[] | null>(null);
  const reload = useCallback(
    () =>
      sourcesApi
        .connections()
        .then(setConnections)
        .catch(() => setConnections((current) => current ?? [])),
    [],
  );
  useEffect(() => {
    void reload();
  }, [reload]);
  return { connections, setConnections, reload };
}
