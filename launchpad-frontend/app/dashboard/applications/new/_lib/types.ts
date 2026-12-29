import type { BuildStrategy } from '@/lib/build-strategy';

export interface NewApplicationForm {
  infrastructure_id: string;
  name: string;
  description: string;
  project_remote_url: string;
  project_branch: string;
  dockerfile_path: string;
  build_strategy: BuildStrategy;
  build_context: string;
  port: number;
  /** VM targets only: a machine type id from the compute's catalog. Empty on managed compute. */
  machine_size: string;
}

export type SetFormField = (k: string, v: string | number) => void;
