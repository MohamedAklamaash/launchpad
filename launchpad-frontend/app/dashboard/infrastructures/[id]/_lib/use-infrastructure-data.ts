import { useEffect, useState, useCallback } from 'react';
import { Infrastructure } from '@/types/infrastructure';
import { ApplicationSummary } from '@/types/application';
import { infrastructureApi } from '@/lib/api/infrastructures';
import { applicationApi } from '@/lib/api/applications';
import { toast } from 'sonner';
import { APP_IN_FLIGHT_STATUSES } from './constants';

export function useInfrastructureData(id: string) {
  const [infra, setInfra] = useState<Infrastructure | null>(null);
  const [apps, setApps] = useState<ApplicationSummary[]>([]);
  const [loading, setLoading] = useState(true);

  const loadData = useCallback(async () => {
    try {
      const [infraData, appsData] = await Promise.all([
        infrastructureApi.get(id),
        applicationApi.list(id),
      ]);
      setInfra(infraData);
      setApps(appsData);
    } catch (error: unknown) {
      const err = error as { response?: { data?: { error?: string } } };
      toast.error(err.response?.data?.error || 'Failed to load data', { id: 'infra-detail-load' });
    } finally {
      setLoading(false);
    }
  }, [id]);

  const appsInFlight = apps.some((a) => APP_IN_FLIGHT_STATUSES.includes(a.status));

  useEffect(() => {
    loadData();
    const interval = setInterval(() => {
      if (infra?.status === 'PENDING' || infra?.status === 'PROVISIONING' || appsInFlight) loadData();
    }, 5000);
    return () => clearInterval(interval);
  }, [id, infra?.status, appsInFlight, loadData]);

  return { infra, apps, loading, loadData };
}
