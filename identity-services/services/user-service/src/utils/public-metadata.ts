const SECRET_KEY = /token|secret|password|credential|api_?key/i;

export function toPublicMetadata(value: unknown): unknown {
    if (Array.isArray(value)) return value.map(toPublicMetadata);
    if (value === null || typeof value !== 'object') return value;
    const clean: Record<string, unknown> = {};
    for (const [key, inner] of Object.entries(value)) {
        if (SECRET_KEY.test(key)) continue;
        clean[key] = toPublicMetadata(inner);
    }
    return clean;
}
