import Redis from 'ioredis';
import { redisConfig } from '@/client/redis';

const redis = new Redis(redisConfig);

const CLAIM_SCRIPT = `
local count = redis.call('INCR', KEYS[1])
if count == 1 then
  redis.call('EXPIRE', KEYS[1], ARGV[1])
end
return count
`;

export const claimOnce = async (key: string, ttlSeconds: number): Promise<boolean> =>
    Number(await redis.eval(CLAIM_SCRIPT, 1, key, String(ttlSeconds))) === 1;
