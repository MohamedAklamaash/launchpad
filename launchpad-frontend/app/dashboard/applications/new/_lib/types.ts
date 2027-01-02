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
  install_command: string;
  build_command: string;
  start_command: string;
  port: number;
  machine_size: string;
}

export type SetFormField = (k: string, v: string | number) => void;
