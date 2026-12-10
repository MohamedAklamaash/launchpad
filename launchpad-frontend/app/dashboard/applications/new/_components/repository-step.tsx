'use client';

import { Input } from '@/components/ui/input';
import { NewApplicationForm, SetFormField } from '../_lib/types';
import { Field, fieldErrorId } from './field';

export function RepositoryStep({ form, set, urlInvalid }: { form: NewApplicationForm; set: SetFormField; urlInvalid: boolean }) {
  return (
    <div className="space-y-4">
      <Field id="app-github-url" label="GitHub URL" hint="https://github.com/owner/repo"
        error={urlInvalid ? 'Enter a GitHub repository URL, like https://github.com/owner/repo.' : undefined}>
        <Input id="app-github-url" value={form.project_remote_url} onChange={(e) => set('project_remote_url', e.target.value)}
          placeholder="https://github.com/user/repo" required className="font-mono"
          aria-invalid={urlInvalid || undefined} aria-describedby={urlInvalid ? fieldErrorId('app-github-url') : undefined} />
      </Field>
      <Field id="app-branch" label="Branch">
        <Input id="app-branch" value={form.project_branch} onChange={(e) => set('project_branch', e.target.value)} className="font-mono" />
      </Field>
      <Field id="app-dockerfile" label="Dockerfile">
        <Input id="app-dockerfile" value={form.dockerfile_path} onChange={(e) => set('dockerfile_path', e.target.value)} className="font-mono" />
      </Field>
      <Field id="app-build-context" label="Build context" hint="optional">
        <Input id="app-build-context" value={form.build_context} onChange={(e) => set('build_context', e.target.value)}
          placeholder="e.g. services/api/ (blank uses the Dockerfile’s folder)" className="font-mono" />
      </Field>
    </div>
  );
}
