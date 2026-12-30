import dns from 'node:dns';
import http from 'node:http';
import https from 'node:https';
import net from 'node:net';
import { env } from '@/config/env';

const MAX_RESPONSE_BYTES = 1024 * 1024;

const blocked = new net.BlockList();
const BLOCKED_V4: [string, number][] = [
    ['0.0.0.0', 8],
    ['10.0.0.0', 8],
    ['100.64.0.0', 10],
    ['127.0.0.0', 8],
    ['169.254.0.0', 16],
    ['172.16.0.0', 12],
    ['192.0.0.0', 24],
    ['192.0.2.0', 24],
    ['192.168.0.0', 16],
    ['198.18.0.0', 15],
    ['198.51.100.0', 24],
    ['203.0.113.0', 24],
    ['224.0.0.0', 3],
];
const BLOCKED_V6: [string, number][] = [
    ['::', 128],
    ['::1', 128],
    ['fc00::', 7],
    ['fe80::', 10],
    ['ff00::', 8],
    ['2001:db8::', 32],
];
BLOCKED_V4.forEach(([address, prefix]) => blocked.addSubnet(address, prefix, 'ipv4'));
BLOCKED_V6.forEach(([address, prefix]) => blocked.addSubnet(address, prefix, 'ipv6'));

export const isPublicAddress = (address: string): boolean => {
    const mapped = /^::ffff:(\d+\.\d+\.\d+\.\d+)$/i.exec(address);
    const candidate = mapped ? mapped[1]! : address;
    const family = net.isIP(candidate);
    if (family === 0) return false;
    return !blocked.check(candidate, family === 4 ? 'ipv4' : 'ipv6');
};

export class UnsafeUrlError extends Error {}

export class ProviderHttpError extends Error {
    constructor(
        readonly status: number,
        message: string,
    ) {
        super(message);
    }
}

const outsideProduction = (): boolean => env.DEPLOY_ENV !== 'production';

const guardedLookup = (
    hostname: string,
    _options: unknown,
    callback: (err: Error | null, address: string, family: number) => void,
): void => {
    dns.lookup(hostname, { all: true }, (error, addresses) => {
        if (error) return callback(error, '', 4);
        if (addresses.length === 0 || !addresses.every((a) => isPublicAddress(a.address))) {
            return callback(
                new UnsafeUrlError(`${hostname} resolves to a private or reserved address`),
                '',
                4,
            );
        }
        const first = addresses[0]!;
        return callback(null, first.address, first.family);
    });
};

export const assertFetchable = (raw: string): URL => {
    const url = new URL(raw);
    if (url.username || url.password) throw new UnsafeUrlError('URL must not contain credentials');
    const schemeOk = url.protocol === 'https:' || (outsideProduction() && url.protocol === 'http:');
    if (!schemeOk) throw new UnsafeUrlError('Only https URLs are allowed');
    const literal = url.hostname.replace(/^\[|\]$/g, '');
    if (!outsideProduction() && net.isIP(literal) !== 0 && !isPublicAddress(literal)) {
        throw new UnsafeUrlError(`${literal} is a private or reserved address`);
    }
    return url;
};

export interface SafeRequest {
    method: 'GET' | 'POST';
    url: string;
    headers?: Record<string, string>;
    form?: Record<string, string>;
    timeoutMs?: number;
}

export const safeJson = async <T>(req: SafeRequest): Promise<T> => {
    const url = assertFetchable(req.url);
    const body = req.form ? new URLSearchParams(req.form).toString() : undefined;
    const headers: Record<string, string> = { accept: 'application/json', ...req.headers };
    if (body !== undefined) {
        headers['content-type'] = 'application/x-www-form-urlencoded';
        headers['content-length'] = String(Buffer.byteLength(body));
    }
    const transport = url.protocol === 'https:' ? https : http;
    return new Promise<T>((resolve, reject) => {
        const request = transport.request(
            url,
            {
                method: req.method,
                headers,
                timeout: req.timeoutMs ?? env.HTTP_REQUEST_TIMEOUT_MS,
                lookup: outsideProduction() ? undefined : (guardedLookup as never),
            },
            (res) => {
                const chunks: Buffer[] = [];
                let total = 0;
                res.on('data', (chunk: Buffer) => {
                    total += chunk.length;
                    if (total > MAX_RESPONSE_BYTES) {
                        request.destroy(new UnsafeUrlError('Response is larger than accepted'));
                        return;
                    }
                    chunks.push(chunk);
                });
                res.on('end', () => {
                    const status = res.statusCode ?? 0;
                    if (status < 200 || status >= 300) {
                        return reject(new ProviderHttpError(status, `HTTP ${status}`));
                    }
                    try {
                        resolve(JSON.parse(Buffer.concat(chunks).toString('utf8')) as T);
                    } catch {
                        reject(new ProviderHttpError(status, 'Response was not JSON'));
                    }
                });
            },
        );
        request.on('timeout', () => request.destroy(new Error('Request timed out')));
        request.on('error', reject);
        if (body !== undefined) request.write(body);
        request.end();
    });
};
