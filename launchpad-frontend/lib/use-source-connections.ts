'use client';

import { useCallback, useEffect, useState } from 'react';
import { sourcesApi, type SourceConnection } from '@/lib/api/sources';

/** The sources this person has connected; null until the first answer. A failed load reads as none. */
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
