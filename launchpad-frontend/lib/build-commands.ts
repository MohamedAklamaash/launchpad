import type { BuildStrategy } from './build-strategy.ts';

export const MAX_COMMAND_LENGTH = 255;
export const TOO_LONG = 'Keep it under 255 characters. Put long commands in a script in your repository and run that.';
export const NOT_ONE_LINE = 'Use a single line. Put several steps in a script in your repository, for example ./start.sh, and run that.';

export type CommandField = 'install' | 'build' | 'start';
export type CommandMethod = 'dockerfile' | 'buildpacks' | 'auto';
export type CommandKey = 'install_command' | 'build_command' | 'start_command';

export interface CommandValues {
  install: string;
  build: string;
  start: string;
}

export const EMPTY_COMMANDS: CommandValues = { install: '', build: '', start: '' };

export const COMMAND_KEYS: Record<CommandField, CommandKey> = {
  install: 'install_command',
  build: 'build_command',
  start: 'start_command',
};

export const COMMAND_LABELS: Record<CommandField, string> = {
  install: 'Install command',
  build: 'Build command',
  start: 'Start command',
};

const GENERIC_PLACEHOLDERS: CommandValues = { install: 'npm ci', build: 'npm run build', start: 'node server.js' };

const HELP: Record<CommandField, string> = {
  install: 'Installs dependencies before the build.',
  build: 'Compiles or bundles your code.',
  start: 'Starts your app. It must listen on the port.',
};

export function commandHelp(field: CommandField, method: CommandMethod): string {
  if (field === 'start' && method === 'dockerfile') return "Replaces the image's CMD.";
  return HELP[field];
}

/** Why a command cannot be saved, in words that say how to fix it; null when it is fine (or empty). */
export function commandProblem(value: string): string | null {
  if (/[\u0000-\u001f\u007f]/.test(value.trim())) return NOT_ONE_LINE;
  if (value.trim().length > MAX_COMMAND_LENGTH) return TOO_LONG;
  return null;
}

export function commandsValid(values: CommandValues): boolean {
  return (Object.keys(values) as CommandField[]).every((f) => commandProblem(values[f]) === null);
}

export interface DetectedCommands {
  commands?: Partial<CommandValues> | null;
  overridable?: string[] | null;
}

export interface CommandContext extends DetectedCommands {
  method: CommandMethod;
}

/** Whether a repository build will use a Dockerfile, from what the wizard or the settings know. */
export function methodFor(hasDockerfile: boolean | null, buildpacksEnabled: boolean, strategy: BuildStrategy): CommandMethod {
  if (!buildpacksEnabled || strategy === 'dockerfile') return 'dockerfile';
  if (strategy === 'buildpacks') return 'buildpacks';
  if (hasDockerfile === null) return 'auto';
  return hasDockerfile ? 'dockerfile' : 'buildpacks';
}

/** The fields that apply: a Dockerfile build takes only a start command; buildpacks take what the detected stack honours. */
export function visibleFields(ctx: CommandContext): CommandField[] {
  if (ctx.method === 'dockerfile') return ['start'];
  const all: CommandField[] = ['install', 'build', 'start'];
  const allowed = ctx.overridable;
  return allowed ? all.filter((f) => allowed.includes(f)) : all;
}

export function placeholderFor(field: CommandField, ctx: CommandContext): string {
  return ctx.commands?.[field]?.trim() || GENERIC_PLACEHOLDERS[field];
}

export interface RunLine {
  field: CommandField;
  label: string;
  text: string;
  source: 'yours' | 'detected' | 'default' | 'dockerfile';
}

export const DOCKERFILE_NOTE = 'Install and Build commands apply to builds without a Dockerfile. Your Dockerfile does those steps.';

/** The "What runs" preview: one line per step, saying whether it is yours, detected, or the default. */
export function whatRuns(ctx: CommandContext, values: CommandValues, fields: CommandField[] = visibleFields(ctx)): RunLine[] {
  return fields.map((field): RunLine => {
    const label = COMMAND_LABELS[field].replace(' command', '');
    const own = values[field].trim();
    if (own) return { field, label, text: own, source: 'yours' };
    if (ctx.method === 'dockerfile') {
      return { field, label, text: "the image's own CMD (its ENTRYPOINT is kept)", source: 'dockerfile' };
    }
    const detected = ctx.commands?.[field]?.trim();
    if (detected) return { field, label, text: detected, source: 'detected' };
    return { field, label, text: "the buildpack's own", source: 'default' };
  });
}

export function runLineText(line: RunLine): string {
  const note = { yours: 'your command', detected: 'detected', default: 'default', dockerfile: 'default' }[line.source];
  return `${line.label}: ${line.text} (${note})`;
}

type CommandPayload = Partial<Record<CommandKey, string>>;

/** The request fields for the commands a person typed: only non-empty values on create. */
export function createCommandPayload(values: CommandValues, fields: CommandField[]): CommandPayload {
  const out: CommandPayload = {};
  for (const f of fields) {
    const v = values[f].trim();
    if (v) out[COMMAND_KEYS[f]] = v;
  }
  return out;
}

/** The request fields for an edit: every field that changed, an empty value clearing it. */
export function updateCommandPayload(before: CommandValues, after: CommandValues): CommandPayload {
  const out: CommandPayload = {};
  for (const f of Object.keys(COMMAND_KEYS) as CommandField[]) {
    if (before[f].trim() !== after[f].trim()) out[COMMAND_KEYS[f]] = after[f].trim();
  }
  return out;
}

export function commandsOf(app: { install_command?: string | null; build_command?: string | null; start_command?: string | null }): CommandValues {
  return { install: app.install_command ?? '', build: app.build_command ?? '', start: app.start_command ?? '' };
}

/** `start_command`, `start` or `edit-start-command` (a link's query or hash) as a field. */
export function editField(raw: string | null | undefined): CommandField | null {
  const key = (raw ?? '').replace(/^#?edit-/, '').replace(/-/g, '_').replace(/_command$/, '');
  return key === 'install' || key === 'build' || key === 'start' ? key : null;
}

export function fieldId(prefix: string, field: CommandField): string {
  return `${prefix}-${field}-command`;
}
