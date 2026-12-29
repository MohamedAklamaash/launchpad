const OFF_VALUES = new Set(['false', '0', 'no', 'off']);

const ON_VALUES = new Set(['true', '1', 'yes', 'on']);

export const parseFlagDefaultOff = (v: unknown): boolean =>
    ON_VALUES.has(
        String(v ?? '')
            .trim()
            .toLowerCase(),
    );

export const parseFlagDefaultOn = (v: unknown): boolean =>
    v === undefined || v === null || !OFF_VALUES.has(String(v).trim().toLowerCase());
