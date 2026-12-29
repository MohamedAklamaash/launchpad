import { chmod, mkdir, readFile, rename, rm, writeFile } from 'node:fs/promises';
import { homedir } from 'node:os';
import path from 'node:path';

export interface StoredConfig {
    token?: string;
    apiUrl?: string;
}

export function configDir(
    env: NodeJS.ProcessEnv = process.env,
    platform: NodeJS.Platform = process.platform,
    home: string = homedir(),
): string {
    if (platform === 'win32') {
        return path.join(env.APPDATA || path.join(home, 'AppData', 'Roaming'), 'launchpad');
    }
    return path.join(env.XDG_CONFIG_HOME || path.join(home, '.config'), 'launchpad');
}

export function configPath(env: NodeJS.ProcessEnv = process.env): string {
    return path.join(configDir(env), 'config.json');
}

export async function readConfig(file: string): Promise<StoredConfig> {
    let raw: string;
    try {
        raw = await readFile(file, 'utf8');
    } catch (err) {
        if ((err as NodeJS.ErrnoException).code === 'ENOENT') return {};
        throw err;
    }
    try {
        const parsed = JSON.parse(raw) as StoredConfig;
        return {
            token: typeof parsed.token === 'string' ? parsed.token : undefined,
            apiUrl: typeof parsed.apiUrl === 'string' ? parsed.apiUrl : undefined,
        };
    } catch {
        throw new Error(
            `Config file ${file} is not valid JSON. Remove it and run \`launchpad login\`.`,
        );
    }
}

export async function writeConfig(file: string, config: StoredConfig): Promise<void> {
    const dir = path.dirname(file);
    await mkdir(dir, { recursive: true, mode: 0o700 });
    await chmod(dir, 0o700);
    const tmp = `${file}.${process.pid}.tmp`;
    await writeFile(tmp, JSON.stringify(config, null, 2) + '\n', { mode: 0o600 });
    await chmod(tmp, 0o600);
    await rename(tmp, file);
}

export async function removeConfig(file: string): Promise<boolean> {
    try {
        await rm(file);
        return true;
    } catch (err) {
        if ((err as NodeJS.ErrnoException).code === 'ENOENT') return false;
        throw err;
    }
}
