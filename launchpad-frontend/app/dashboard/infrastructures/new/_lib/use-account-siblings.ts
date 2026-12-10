import { useState, useEffect, useCallback } from 'react';
import { infrastructureApi } from '@/lib/api/infrastructures';
import { AwsComputeType, Infrastructure, InfrastructureCreateResponse } from '@/types/infrastructure';
import { widestComputeType } from '@/lib/onboarding-cloudformation';

export function useAccountSiblings(createdInfra: InfrastructureCreateResponse, cfnUiEnabled: boolean) {
  const [accountSiblings, setAccountSiblings] = useState<Infrastructure[] | null>(null);
  const [siblingsLoading, setSiblingsLoading] = useState(false);
  const [siblingsError, setSiblingsError] = useState(false);

  const loadSiblings = useCallback(async () => {
    setSiblingsLoading(true);
    setSiblingsError(false);
    try {
      const all = await infrastructureApi.list();
      setAccountSiblings(
        all.filter((i) => i.id !== createdInfra.id && i.code === createdInfra.code && i.is_cloud_authenticated),
      );
    } catch {
      setSiblingsError(true);
    } finally {
      setSiblingsLoading(false);
    }
  }, [createdInfra]);

  useEffect(() => {
    if (cfnUiEnabled) loadSiblings();
  }, [cfnUiEnabled, loadSiblings]);

  const cfnSiblings = (accountSiblings ?? []).filter((s) => s.onboarding_method === 'cloudformation');
  const scriptSiblings = (accountSiblings ?? []).filter((s) => (s.onboarding_method ?? 'script') === 'script');
  const cfnAccountState: 'fresh' | 'cfn_sibling' | 'script_sibling' =
    cfnSiblings.length > 0 ? 'cfn_sibling' : scriptSiblings.length > 0 ? 'script_sibling' : 'fresh';
  const siblingsResolved = accountSiblings !== null || siblingsError;

  const recommendedComputeType: AwsComputeType = widestComputeType([createdInfra.compute_type, ...cfnSiblings.map((s) => s.compute_type)].filter((c): c is AwsComputeType => c === "ecs_fargate" || c === "eks"));
  const mergedExternalIds = [createdInfra.id, ...cfnSiblings.map((s) => s.id)];
  const cfnStackName = cfnSiblings.find((s) => s.cfn_stack_name)?.cfn_stack_name ?? null;

  return {
    siblingsLoading,
    siblingsError,
    loadSiblings,
    cfnAccountState,
    siblingsResolved,
    recommendedComputeType,
    mergedExternalIds,
    cfnStackName,
  };
}
