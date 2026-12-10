import { useState } from 'react';
import { infrastructureApi } from '@/lib/api/infrastructures';
import { toast } from 'sonner';

export function useCompleteExit(id: string, loadData: () => Promise<void>) {
  const [completeExitOpen, setCompleteExitOpen] = useState(false);
  const [completingExit, setCompletingExit] = useState(false);

  const handleCompleteExit = async () => {
    setCompletingExit(true);
    try {
      const { status: httpStatus } = await infrastructureApi.completeExit(id);
      if (httpStatus === 202) {
        toast.info('DNS teardown is still running. Retry to finish the exit.');
        return;
      }
      toast.success('Exit complete. Platform DNS records are removed.');
      setCompleteExitOpen(false);
      await loadData();
    } catch (error: unknown) {
      const err = error as { response?: { status?: number; data?: { error?: string } } };
      if (err.response?.status === 409) {
        toast.error('This infrastructure has already exited');
        setCompleteExitOpen(false);
      } else {
        toast.error(err.response?.data?.error || 'Failed to complete exit');
      }
    } finally {
      setCompletingExit(false);
    }
  };

  return { completeExitOpen, setCompleteExitOpen, completingExit, handleCompleteExit };
}
