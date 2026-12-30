export type EnvRow = [string, string];

const KEY = /^[A-Za-z_][A-Za-z0-9_.-]*$/;
const SECRET_KEY = /(SECRET|TOKEN|PASSWORD|PASSWD|PRIVATE|CREDENTIAL|API_?KEY|ACCESS_?KEY|AUTH|SIGNING|ENCRYPTION|DSN|DATABASE_URL|CONNECTION_STRING|_KEY$|^KEY$)/i;

function unescapeDouble(raw: string): string {
  return raw.replace(/\\([nrt"\\])/g, (_, c: string) => ({ n: '\n', r: '\r', t: '\t', '"': '"', '\\': '\\' })[c] ?? c);
}

function readValue(first: string, rest: string[]): { value: string; used: number } {
  const text = first.trimStart();
  const quote = text[0];
  if (quote !== '"' && quote !== "'") {
    const hash = text.search(/\s#/);
    return { value: (hash === -1 ? text : text.slice(0, hash)).trim(), used: 0 };
  }
  let body = text.slice(1);
  let used = 0;
  for (;;) {
    let end = -1;
    for (let i = 0; i < body.length; i += 1) {
      if (quote === '"' && body[i] === '\\') i += 1;
      else if (body[i] === quote) {
        end = i;
        break;
      }
    }
    if (end !== -1) {
      const inner = body.slice(0, end);
      return { value: quote === '"' ? unescapeDouble(inner) : inner, used };
    }
    if (used >= rest.length) return { value: (quote === '"' ? unescapeDouble(body) : body).trimEnd(), used };
    body += `\n${rest[used]}`;
    used += 1;
  }
}

/** KEY=VALUE lines of a .env file: `export` prefixes, comments, single and double quotes (multi-line too) and blank lines. */
export function parseEnvText(text: string): EnvRow[] {
  const lines = text.replace(/^\uFEFF/, '').split(/\r?\n/);
  const rows: EnvRow[] = [];
  for (let i = 0; i < lines.length; i += 1) {
    const line = lines[i].trim();
    if (!line || line.startsWith('#')) continue;
    const eq = line.indexOf('=');
    if (eq === -1) continue;
    const key = line.slice(0, eq).replace(/^export\s+/, '').trim();
    if (!KEY.test(key)) continue;
    const { value, used } = readValue(line.slice(eq + 1), lines.slice(i + 1));
    i += used;
    rows.push([key, value]);
  }
  return rows;
}

/** New values replace old ones for the same key; order is kept, new keys go last. */
export function mergeEnvRows(current: EnvRow[], incoming: EnvRow[]): EnvRow[] {
  const map = new Map(current.filter(([k]) => k));
  for (const [k, v] of incoming) map.set(k, v);
  return [...map.entries()];
}

export function isSecretKey(key: string): boolean {
  return SECRET_KEY.test(key);
}

/** Keys the repository names but the form does not hold yet, as empty rows to fill in. */
export function withNeededRows(current: EnvRow[], needed: string[]): EnvRow[] {
  const have = new Set(current.map(([k]) => k));
  return [...current.filter(([k, v]) => k || v), ...needed.filter((k) => !have.has(k)).map((k): EnvRow => [k, ''])];
}

/** What the request carries: rows with a key and a value; an empty "needed" row is skipped. */
export function envPayload(rows: EnvRow[]): Record<string, string> {
  return Object.fromEntries(rows.filter(([k, v]) => k.trim() && v !== ''));
}
