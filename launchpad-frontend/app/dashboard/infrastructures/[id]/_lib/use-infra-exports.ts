import { useState } from 'react';
import { infrastructureApi } from '@/lib/api/infrastructures';
import { toast } from 'sonner';
import { extractBlobErrorMessage, retryAfterHint, withHint } from './errors';

export function useInfraExports(id: string) {
  const [downloadingEvidence, setDownloadingEvidence] = useState(false);
  const [exitExportOpen, setExitExportOpen] = useState(false);
  const [downloadingExitExport, setDownloadingExitExport] = useState(false);

  const handleDownloadEvidencePack = async () => {
    setDownloadingEvidence(true);
    try {
      const blob = await infrastructureApi.downloadEvidencePack(id);
      const url = window.URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = `evidence-pack-${id}.zip`;
      document.body.appendChild(link);
      link.click();
      link.remove();
      setTimeout(() => window.URL.revokeObjectURL(url), 1000);
    } catch (error: unknown) {
      toast.error(await extractBlobErrorMessage(error));
    } finally {
      setDownloadingEvidence(false);
    }
  };

  const handleDownloadExitExport = async () => {
    setDownloadingExitExport(true);
    try {
      const blob = await infrastructureApi.downloadExitExport(id);
      const url = window.URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = `exit-export-${id}.zip`;
      document.body.appendChild(link);
      link.click();
      link.remove();
      setTimeout(() => window.URL.revokeObjectURL(url), 1000);
      setExitExportOpen(false);
    } catch (error: unknown) {
      toast.error(withHint(await extractBlobErrorMessage(error, 'Failed to download exit export'), retryAfterHint(error)));
    } finally {
      setDownloadingExitExport(false);
    }
  };

  return {
    downloadingEvidence,
    handleDownloadEvidencePack,
    exitExportOpen,
    setExitExportOpen,
    downloadingExitExport,
    handleDownloadExitExport,
  };
}
