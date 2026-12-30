'use client';

import { useRef, useState } from 'react';
import { Input } from '@/components/ui/input';
import { Plus, X, Upload, ClipboardPaste, Eye, EyeOff } from 'lucide-react';
import { isSecretKey, mergeEnvRows, parseEnvText, type EnvRow } from '@/lib/env-text';
import { cn } from '@/lib/utils';

interface Props {
  envs: EnvRow[];
  onChange: (envs: EnvRow[]) => void;
  hideTitle?: boolean;
  /** Variable names the repository asks for; an empty one shows a "Needed" chip. */
  needed?: string[];
}

const actionCls = 'flex items-center gap-1 rounded-sm text-xs text-muted-foreground outline-none transition-colors hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring/60 ';

function PasteBox({ onAdd }: { onAdd: (rows: EnvRow[]) => void }) {
  const [text, setText] = useState('');
  const rows = parseEnvText(text);
  const add = () => {
    if (rows.length === 0) return;
    onAdd(rows);
    setText('');
  };
  return (
    <div className="space-y-2 rounded-md border border-border bg-surface-1 p-3">
      <label htmlFor="env-paste" className="text-xs font-medium text-foreground/90">Paste a .env file</label>
      <textarea
        id="env-paste"
        value={text}
        onChange={(e) => setText(e.target.value)}
        onPaste={(e) => {
          const pasted = parseEnvText(e.clipboardData.getData('text'));
          if (pasted.length === 0) return;
          e.preventDefault();
          onAdd(pasted);
          setText('');
        }}
        rows={4}
        spellCheck={false}
        autoComplete="off"
        placeholder={'DATABASE_URL="postgres://…"\nexport API_KEY=abc123\n# comments are skipped'}
        className="block w-full resize-y rounded-md border border-input bg-background px-3 py-2 font-mono text-xs text-foreground outline-none placeholder:text-faint focus-visible:ring-2 focus-visible:ring-ring/60"
      />
      <div className="flex items-center justify-between gap-3">
        <p role="status" className="text-xs text-muted-foreground">
          {text.trim() === '' ? 'KEY=VALUE per line. Quotes, comments and export are understood.' : `${rows.length} ${rows.length === 1 ? 'variable' : 'variables'} found`}
        </p>
        <button type="button" onClick={add} disabled={rows.length === 0}
          className="rounded-md border border-border px-2.5 py-1 text-xs font-medium text-foreground outline-none transition-colors hover:bg-surface-2 focus-visible:ring-2 focus-visible:ring-ring/60 disabled:opacity-50">
          Add variables
        </button>
      </div>
    </div>
  );
}

function ValueInput({ row, value, secret, onChange, onPaste }: {
  row: number; value: string; secret: boolean; onChange: (v: string) => void; onPaste: (e: React.ClipboardEvent) => void;
}) {
  const [shown, setShown] = useState(false);
  const masked = secret && !shown;
  return (
    <div className="flex flex-1 items-center gap-1 px-4 py-1.5">
      <Input
        type={masked ? 'password' : 'text'}
        placeholder="value"
        aria-label={`Value, row ${row}`}
        autoComplete="off"
        spellCheck={false}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        onPaste={onPaste}
        className="h-8 border-0 bg-transparent pl-0 font-mono text-xs text-foreground/90 placeholder:text-faint focus-visible:ring-0"
      />
      {secret && (
        <button type="button" aria-label={`${shown ? 'Hide' : 'Show'} value, row ${row}`} aria-pressed={shown} onClick={() => setShown((s) => !s)}
          className="rounded-sm p-1 text-muted-foreground outline-none hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring/60">
          {shown ? <EyeOff className="size-3.5" /> : <Eye className="size-3.5" />}
        </button>
      )}
    </div>
  );
}

export function EnvEditor({ envs, onChange, hideTitle, needed = [] }: Props) {
  const fileRef = useRef<HTMLInputElement>(null);
  const [pasteOpen, setPasteOpen] = useState(false);
  const add = (rows: EnvRow[]) => onChange(mergeEnvRows(envs, rows));
  const setRow = (i: number, k: string, v: string) => onChange(envs.map((row, idx) => (idx === i ? [k, v] : row)));

  const handlePaste = (e: React.ClipboardEvent) => {
    const text = e.clipboardData.getData('text');
    if (!text.includes('=')) return;
    const parsed = parseEnvText(text);
    if (parsed.length < 2) return;
    e.preventDefault();
    add(parsed);
  };

  const handleFile = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    const reader = new FileReader();
    reader.onload = (ev) => add(parseEnvText(String(ev.target?.result ?? '')));
    reader.readAsText(file);
    e.target.value = '';
  };

  const showPaste = pasteOpen || envs.every(([, v]) => v === '');
  const waiting = envs.filter(([k, v]) => k && v === '' && needed.includes(k)).length;

  return (
    <div className="space-y-2">
      <div className={`flex items-center ${hideTitle ? 'justify-end' : 'justify-between'} px-0.5`}>
        {!hideTitle && <h2 className="text-sm font-medium text-foreground">Environment variables</h2>}
        <div className="flex items-center gap-3">
          <button type="button" onClick={() => fileRef.current?.click()} className={actionCls}>
            <Upload className="size-3" /> Upload .env
          </button>
          <button type="button" aria-expanded={showPaste} aria-controls="env-paste" onClick={() => setPasteOpen((o) => !o)} className={actionCls}>
            <ClipboardPaste className="size-3" /> Paste .env
          </button>
          <button type="button" onClick={() => onChange([...envs, ['', '']])} className={actionCls}>
            <Plus className="size-3" /> Add
          </button>
        </div>
      </div>

      <input ref={fileRef} type="file" accept=".env,.txt,text/plain" aria-label="Upload a .env file" className="hidden" onChange={handleFile} />

      {showPaste && <PasteBox onAdd={add} />}

      {waiting > 0 && (
        <p className="px-0.5 text-xs text-muted-foreground">
          The repository&apos;s .env.example names {waiting} {waiting === 1 ? 'variable' : 'variables'} still empty. Fill them in, or deploy and set them later; an empty one is not sent.
        </p>
      )}

      {envs.length > 0 && (
        <div className="divide-y divide-border overflow-hidden rounded-md border border-border bg-surface-1">
          {envs.map(([k, v], i) => (
            <div key={i} className="group flex items-center transition-colors focus-within:bg-surface-2">
              <div className="flex flex-1 items-center gap-2 border-r border-border px-4 py-1.5">
                <Input
                  placeholder="KEY"
                  aria-label={`Variable name, row ${i + 1}`}
                  value={k}
                  onChange={(e) => setRow(i, e.target.value.toUpperCase(), v)}
                  onPaste={handlePaste}
                  className="h-8 border-0 bg-transparent pl-0 font-mono text-xs font-medium text-foreground placeholder:text-faint focus-visible:ring-0"
                />
                {needed.includes(k) && v === '' && (
                  <span className={cn('shrink-0 rounded-sm border border-warning/45 bg-background px-1.5 py-px font-mono text-[0.6875rem] leading-4 text-warning')}>Needed</span>
                )}
              </div>
              <ValueInput row={i + 1} value={v} secret={isSecretKey(k)} onChange={(nv) => setRow(i, k, nv)} onPaste={handlePaste} />
              <button type="button" aria-label={`Remove row ${i + 1}`} onClick={() => onChange(envs.filter((_, idx) => idx !== i))}
                className="flex shrink-0 items-center self-stretch px-3 text-muted-foreground outline-none transition-colors hover:text-destructive focus-visible:text-destructive focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring/60">
                <X className="size-3.5" />
              </button>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
