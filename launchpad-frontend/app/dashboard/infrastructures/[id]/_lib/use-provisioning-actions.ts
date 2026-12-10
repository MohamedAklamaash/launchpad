import { useState } from 'react';
import { infrastructureApi } from '@/lib/api/infrastructures';
import { toast } from 'sonner';

export function useProvisioningActions(id: string, loadData: () => Promise<void>) {
  const [reprovisioning, setReprovisioning] = useState(false);
  const [verifyingCfn, setVerifyingCfn] = useState(false);

  const handleCfnVerify = async () => {
    setVerifyingCfn(true);
    try {
      await infrastructureApi.cfnVerify(id);
      toast.success('Connection verified. Provisioning is queued.');
      await loadData();
    } catch (error: unknown) {
      const err = error as { response?: { status?: number; data?: { error?: string; retry_after_seconds?: number } } };
      const status = err.response?.status;
      const message = err.response?.data?.error;
      if (status === 400) {
        toast.error(message || 'LaunchpadDeploymentRole is not tagged as CloudFormation-managed yet. Launch the stack first.');
      } else if (status === 403) {
        const retrySeconds = err.response?.data?.retry_after_seconds;
        toast.error(message || (retrySeconds ? `AssumeRole failed. Try again in ${retrySeconds}s.` : 'AssumeRole failed.'));
      } else if (status === 404) {
        toast.error(message || 'CloudFormation onboarding is not available on this deployment.');
      } else if (status === 429) {
        toast.error(message || 'Too many requests for this operation. Try again later.');
      } else {
        toast.error(message || 'Failed to verify the connection');
      }
    } finally {
      setVerifyingCfn(false);
    }
  };

  const handleReprovision = async () => {
    setReprovisioning(true);
    try {
      await infrastructureApi.reprovision(id);
      toast.success('Re-provisioning queued');
      await loadData();
    } catch (error: unknown) {
      const err = error as { response?: { data?: { error?: string } } };
      toast.error(err.response?.data?.error || 'Failed to queue re-provisioning');
    } finally {
      setReprovisioning(false);
    }
  };

  return { reprovisioning, verifyingCfn, handleCfnVerify, handleReprovision };
}
