'use client';

import { Input } from '@/components/ui/input';
import { NewApplicationForm, SetFormField } from '../_lib/types';
import { Field } from './field';

export function RepositoryStep({ form, set }: { form: NewApplicationForm; set: SetFormField }) {
  return (
    <div className="space-y-4">
      <Field id="app-github-url" label="GitHub URL" hint="https://github.com/owner/repo">
        <Input id="app-github-url" value={form.project_remote_url} onChange={(e) => set('project_remote_url', e.target.value)}
          placeholder="https://github.com/user/repo" required className="font-mono" />
      </Field>
      <Field id="app-branch" label="Branch">
        <Input id="app-branch" value={form.project_branch} onChange={(e) => set('project_branch', e.target.value)} className="font-mono" />
      </Field>
      <Field id="app-dockerfile" label="Dockerfile">
        <Input id="app-dockerfile" value={form.dockerfile_path} onChange={(e) => set('dockerfile_path', e.target.value)} className="font-mono" />
      </Field>
      <Field id="app-build-context" label="Build Context" hint="monorepo root">
        <Input id="app-build-context" value={form.build_context} onChange={(e) => set('build_context', e.target.value)}
          placeholder="e.g. identity-services/ (leave blank for auto)" className="font-mono" />
      </Field>
    </div>
  );
}
