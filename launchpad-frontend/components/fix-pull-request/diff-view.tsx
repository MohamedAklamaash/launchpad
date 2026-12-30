import { fileStatusLabel, lineNumber, modeChangeText } from '@/lib/fix-proposals';
import { cn } from '@/lib/utils';
import type { DiffLine, FixFileDiff } from '@/types/fix-proposals';

const ROW: Record<DiffLine['type'], string> = {
  add: 'bg-success-soft',
  del: 'bg-destructive-soft',
  ctx: '',
  hunk: 'bg-muted text-muted-foreground',
};
const MARK: Record<DiffLine['type'], string> = { add: '+', del: '-', ctx: ' ', hunk: '' };
const SPOKEN: Record<DiffLine['type'], string> = { add: 'Added: ', del: 'Removed: ', ctx: '', hunk: '' };

function Row({ line }: { line: DiffLine }) {
  const number = lineNumber(line);
  return (
    <tr className={cn('align-top', ROW[line.type])} data-line-type={line.type}>
      <td className="w-10 select-none border-r border-border px-2 text-right text-muted-foreground">{number ?? ''}</td>
      <td className="w-5 select-none px-1 text-center text-muted-foreground" aria-hidden="true">{MARK[line.type]}</td>
      <td className="whitespace-pre pr-3">
        <span className="sr-only">{SPOKEN[line.type]}</span>
        {line.text}
      </td>
    </tr>
  );
}

/** One file's change, read-only, with line numbers; a mode-only change says so instead of showing lines. */
export function FileDiff({ file }: { file: FixFileDiff }) {
  const modeText = modeChangeText(file);
  return (
    <section aria-label={`Changes to ${file.path}`} className="overflow-hidden rounded-md border border-border" data-testid="fix-file-diff">
      <header className="flex flex-wrap items-center justify-between gap-2 border-b border-border bg-surface-1 px-3 py-1.5">
        <h3 className="min-w-0 break-all font-mono text-xs font-medium text-foreground">{file.path}</h3>
        <span className="text-xs text-muted-foreground">{fileStatusLabel(file)}</span>
      </header>
      {modeText ? (
        <p className="px-3 py-2 font-mono text-xs text-foreground">{modeText}. The file&apos;s text is not changed.</p>
      ) : (
        <div className="max-h-72 overflow-auto" tabIndex={0} role="region" aria-label={`Lines of ${file.path}`}>
          <table className="w-full border-collapse font-mono text-xs leading-5">
            <tbody>
              {file.lines.map((line, i) => (
                <Row key={`${i}-${line.type}`} line={line} />
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
