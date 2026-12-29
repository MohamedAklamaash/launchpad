import { stripControl } from 'launchpad-api-client';
import type { Io } from './io';

export interface Out {
    json: boolean;
    line(text: string): void;
    data(value: unknown): void;
}

export function makeOut(io: Io, json: boolean): Out {
    return {
        json,
        line: (text) => {
            if (!json) io.stdout.write(stripControl(text) + '\n');
        },
        data: (value) => {
            if (json) io.stdout.write(JSON.stringify(value) + '\n');
        },
    };
}

export function table(rows: string[][], header: string[]): string {
    const all = [header, ...rows].map((r) => r.map((c) => stripControl(c)));
    const widths = header.map((_, i) => Math.max(...all.map((r) => (r[i] ?? '').length)));
    return all
        .map((r) =>
            r
                .map((c, i) => c.padEnd(widths[i] ?? 0))
                .join('  ')
                .trimEnd(),
        )
        .join('\n');
}

export function cell(value: unknown): string {
    return value === undefined || value === null || value === '' ? '-' : String(value);
}
