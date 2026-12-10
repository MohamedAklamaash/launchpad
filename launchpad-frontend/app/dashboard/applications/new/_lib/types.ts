export interface NewApplicationForm {
  infrastructure_id: string;
  name: string;
  description: string;
  project_remote_url: string;
  project_branch: string;
  dockerfile_path: string;
  build_context: string;
  port: number;
  alloted_cpu: number;
  alloted_memory: number;
}

export type SetFormField = (k: string, v: string | number) => void;
