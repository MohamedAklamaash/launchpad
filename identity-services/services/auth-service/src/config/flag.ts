const OFF_VALUES = new Set(['false', '0', 'no', 'off']);

export const parseFlagDefaultOn = (v: unknown): boolean =>
    v === undefined || v === null || !OFF_VALUES.has(String(v).trim().toLowerCase());
