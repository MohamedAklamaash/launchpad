'use client';

import { useCallback, useEffect, useState } from 'react';
import { toast } from 'sonner';
import { applicationApi } from '@/lib/api/applications';
import { infrastructureApi } from '@/lib/api/infrastructures';
import type { Application, Deployment } from '@/types/application';
import type { Infrastructure } from '@/types/infrastructure';

const MAX_APPS_FOR_ACTIVITY = 12;
const ACTIVITY_LIMIT = 6;

export interface Activity {
  deployment: Deployment;
  app: Pick<Application, 'id' | 'name' | 'infrastructure_id'>;
}

export interface OverviewData {
  state: 'loading' | 'ready' | 'failed';
  infrastructures: Infrastructure[];
  apps: Application[] | null;
  activity: Activity[] | null;
  retry: () => void;
}

async function loadActivity(apps: Application[]): Promise<Activity[]> {
  const recent = [...apps]
    .sort((a, b) => Date.parse(b.updated_at) - Date.parse(a.updated_at))
    .slice(0, MAX_APPS_FOR_ACTIVITY);
  const lists = await Promise.all(
    recent.map((app) =>
      applicationApi
        .listDeployments(app.id)
        .then((ds) => ds.map((deployment) => ({ deployment, app })))
        .catch(() => [] as Activity[]),
    ),
  );
  return lists
    .flat()
    .sort((a, b) => Date.parse(b.deployment.created_at) - Date.parse(a.deployment.created_at))
    .slice(0, ACTIVITY_LIMIT);
}

export function useOverviewData(canListDeployments: boolean): OverviewData {
  const [state, setState] = useState<OverviewData['state']>('loading');
  const [infrastructures, setInfrastructures] = useState<Infrastructure[]>([]);
  const [apps, setApps] = useState<Application[] | null>(null);
  const [activity, setActivity] = useState<Activity[] | null>(null);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let live = true;
    (async () => {
      try {
        const infras = await infrastructureApi.list();
        if (!live) return;
        setInfrastructures(infras);
        setState('ready');
        const lists = await Promise.all(infras.map((i) => applicationApi.list(i.id).catch(() => [] as Application[])));
        if (!live) return;
        const all = lists.flatMap((list, idx) => list.map((app) => ({ ...app, infrastructure_id: infras[idx].id })));
        setApps(all);
      } catch (error: unknown) {
        if (!live) return;
        const err = error as { response?: { data?: { error?: string } } };
        toast.error(err.response?.data?.error || 'Could not load your cloud accounts', { id: 'overview-load' });
        setState('failed');
      }
    })();
    return () => {
      live = false;
    };
  }, [attempt]);

  useEffect(() => {
    if (!apps || !canListDeployments) return;
    let live = true;
    loadActivity(apps).then((feed) => live && setActivity(feed));
    return () => {
      live = false;
    };
  }, [apps, canListDeployments]);

  const retry = useCallback(() => {
    setState('loading');
    setApps(null);
    setActivity(null);
    setAttempt((n) => n + 1);
  }, []);

  return { state, infrastructures, apps, activity, retry };
}
