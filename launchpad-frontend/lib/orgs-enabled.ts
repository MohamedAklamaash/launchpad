const OFF_VALUES = ['false', '0', 'no', 'off'];

export const parseOrgsEnabled = (value: string | undefined): boolean =>
    value === undefined || !OFF_VALUES.includes(value.trim().toLowerCase());

export const ORGS_ENABLED = parseOrgsEnabled(process.env.NEXT_PUBLIC_ORGS_ENABLED);
