import { useState } from 'react';
import { useRouter } from 'next/navigation';
import { Infrastructure, InvitedUserSummary } from '@/types/infrastructure';
import { infrastructureApi } from '@/lib/api/infrastructures';
import { toast } from 'sonner';

export function useInfraSettingsActions(id: string, infra: Infrastructure | null, loadData: () => Promise<void>) {
  const router = useRouter();
  const [removingUserId, setRemovingUserId] = useState<string | null>(null);
  const [editingName, setEditingName] = useState(false);
  const [infraName, setInfraName] = useState('');
  const [savingName, setSavingName] = useState(false);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [deleting, setDeleting] = useState(false);

  const handleRenameInfra = async () => {
    if (!infraName.trim() || infraName === infra?.name) { setEditingName(false); return; }
    setSavingName(true);
    try {
      await infrastructureApi.updateConfig(id, { name: infraName.trim() });
      toast.success('Infrastructure renamed');
      await loadData();
      setEditingName(false);
    } catch (error: unknown) {
      const err = error as { response?: { data?: { error?: string } } };
      toast.error(err.response?.data?.error || 'Failed to rename');
    } finally {
      setSavingName(false);
    }
  };

  const handleRemoveUser = async (targetUser: InvitedUserSummary) => {
    setRemovingUserId(targetUser.id);
    try {
      await infrastructureApi.removeUser(id, targetUser.id);
      toast.success(`${targetUser.user_name} removed`);
      await loadData();
    } catch (error: unknown) {
      const err = error as { response?: { data?: { error?: string } } };
      toast.error(err.response?.data?.error || 'Failed to remove user');
    } finally {
      setRemovingUserId(null);
    }
  };

  const handleDeleteInfra = async () => {
    setDeleting(true);
    try {
      await infrastructureApi.delete(id);
      const wasActive = infra?.status === 'ACTIVE';
      toast.success(wasActive ? 'Destroy queued. Launchpad is tearing down your cloud resources.' : 'Infrastructure deleted');
      router.push('/dashboard/infrastructures');
    } catch (error: unknown) {
      const err = error as { response?: { data?: { error?: string } } };
      toast.error(err.response?.data?.error || 'Failed to delete infrastructure');
    } finally {
      setDeleting(false);
      setDeleteOpen(false);
    }
  };

  return {
    removingUserId,
    editingName,
    setEditingName,
    infraName,
    setInfraName,
    savingName,
    deleteOpen,
    setDeleteOpen,
    deleting,
    handleRenameInfra,
    handleRemoveUser,
    handleDeleteInfra,
  };
}
