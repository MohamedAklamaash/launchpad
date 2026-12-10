'use client';

import { useCallback, useEffect, useState } from 'react';
import Link from 'next/link';
import { Plus, Server } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { buttonVariants } from '@/components/ui/button-variants';
import { EmptyState } from '@/components/ui/empty-state';
import { PageHeader } from '@/components/layout/page-header';
import { InfrastructureList, InfrastructureListSkeleton } from '@/components/infrastructure-list';
import { Infrastructure } from '@/types/infrastructure';
import { infrastructureApi } from '@/lib/api/infrastructures';
import { useOrgRole } from '@/lib/use-org-role';
import { toast } from 'sonner';

export default function InfrastructuresPage() {
  const [infrastructures, setInfrastructures] = useState<Infrastructure[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadFailed, setLoadFailed] = useState(false);
  const canCreate = useOrgRole().allow('create_infrastructure', true);

  const fetchList = useCallback(() => {
    infrastructureApi.list()
      .then(setInfrastructures)
      .catch((e) => {
        setLoadFailed(true);
        toast.error(e.response?.data?.error || 'Could not load your cloud accounts', { id: 'infra-list-load' });
      })
      .finally(() => setLoading(false));
  }, []);

  useEffect(() => {
    fetchList();
  }, [fetchList]);

  const retry = () => {
    setLoading(true);
    setLoadFailed(false);
    fetchList();
  };

  const addAccount = (
    <Link href="/dashboard/infrastructures/new" className={buttonVariants()}>
      <Plus className="size-4" />
      Add infrastructure
    </Link>
  );

  return (
    <div>
      <PageHeader
        title="Infrastructure"
        description="The cloud accounts Launchpad deploys into, on AWS, Google Cloud and Azure."
        actions={canCreate && !loading && infrastructures.length > 0 ? addAccount : undefined}
      />

      {loading ? (
        <InfrastructureListSkeleton />
      ) : loadFailed ? (
        <EmptyState
          icon={Server}
          title="Could not load your cloud accounts"
          description="Check your connection and try again."
          action={<Button variant="outline" onClick={retry}>Try again</Button>}
        />
      ) : infrastructures.length === 0 ? (
        canCreate ? (
          <EmptyState
            icon={Server}
            title="No infrastructure yet"
            description="Connect a cloud account, run the onboarding script in it, and Launchpad takes it from there."
            action={addAccount}
          />
        ) : (
          <EmptyState
            icon={Server}
            title="No infrastructure shared with you yet"
            description="An owner or admin needs to give you access. Once they do, the account shows up here."
          />
        )
      ) : (
        <InfrastructureList items={infrastructures} />
      )}
    </div>
  );
}
