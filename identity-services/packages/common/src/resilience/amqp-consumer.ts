import { connect, type Channel, type ChannelModel, type ConsumeMessage } from 'amqplib';
import { CreateLogger } from '../utils/logger.js';

const rootLogger = CreateLogger({ name: 'resilience' });

const DEFAULT_HEARTBEAT_SECONDS = 60;
const MAX_RETRY_DELAY_MS = 30_000;

export interface AmqpConsumerOptions {
    url: string;
    exchange: string;
    exchangeType?: string;
    queue: string;
    routingKey: string;
    prefetchCount?: number;
    /** 0 (the default) retries forever. */
    maxRetries?: number;
    retryDelay?: number;
    heartbeatSeconds?: number;
    name?: string;
    /** Test seam; amqplib's connect by default. */
    connectFn?: (url: string) => Promise<ChannelModel>;
}

export type MessageHandler = (msg: ConsumeMessage, channel: Channel) => Promise<void>;

export function withHeartbeat(url: string, seconds: number): string {
    if (/[?&]heartbeat=/.test(url)) return url;
    return `${url}${url.includes('?') ? '&' : '?'}heartbeat=${seconds}`;
}

/**
 * Consumes one queue for the life of the process. A closed connection, a closed or errored
 * channel, and a broker-side cancel (the queue was deleted, a node failed over) all tear the
 * connection down and reconnect with jittered exponential backoff. Before, only a closed
 * connection reconnected: a channel-level close left the consumer silently dead.
 */
export class ResilientAmqpConsumer {
    private channel: Channel | null = null;
    private connection: ChannelModel | null = null;
    private handler: MessageHandler | null = null;
    private stopped = false;
    private reconnecting = false;
    private retryCount = 0;
    private inFlight = 0;
    private generation = 0;

    private readonly url: string;
    private readonly exchange: string;
    private readonly exchangeType: string;
    private readonly queue: string;
    private readonly routingKey: string;
    private readonly prefetchCount: number;
    private readonly maxRetries: number;
    private readonly retryDelay: number;
    private readonly connectFn: (url: string) => Promise<ChannelModel>;
    private readonly log: ReturnType<typeof rootLogger.child>;

    constructor(options: AmqpConsumerOptions) {
        this.url = withHeartbeat(
            options.url,
            options.heartbeatSeconds ?? DEFAULT_HEARTBEAT_SECONDS,
        );
        this.exchange = options.exchange;
        this.exchangeType = options.exchangeType ?? 'topic';
        this.queue = options.queue;
        this.routingKey = options.routingKey;
        this.prefetchCount = options.prefetchCount ?? 10;
        this.maxRetries = options.maxRetries ?? 0;
        this.retryDelay = options.retryDelay ?? 1_000;
        this.connectFn = options.connectFn ?? ((url) => connect(url));
        this.log = rootLogger.child({ amqpConsumer: options.name ?? options.queue });
    }

    async start(handler: MessageHandler): Promise<void> {
        this.handler = handler;
        await this.attemptConnect();
    }

    isConnected(): boolean {
        return this.channel !== null;
    }

    async stop(): Promise<void> {
        this.stopped = true;
        this.log.info(
            { inFlight: this.inFlight },
            'Stopping consumer – draining in-flight messages',
        );

        const deadline = Date.now() + 10_000;
        while (this.inFlight > 0 && Date.now() < deadline) {
            await new Promise((r) => setTimeout(r, 100));
        }

        try {
            await this.channel?.close();
            await this.connection?.close();
        } catch (err) {
            this.log.error({ err }, 'Error closing AMQP consumer');
        } finally {
            this.channel = null;
            this.connection = null;
        }
    }

    private async attemptConnect(): Promise<void> {
        this.log.info('Connecting to RabbitMQ...');
        const generation = ++this.generation;
        const conn = await this.connectFn(this.url);
        this.connection = conn;
        conn.on('close', () => this.lost(generation, 'connection closed'));
        conn.on('error', (err) => this.log.error({ err }, 'RabbitMQ connection error'));

        let ch: Channel;
        try {
            ch = await conn.createChannel();
            ch.on('close', () => this.lost(generation, 'channel closed'));
            ch.on('error', (err) => this.log.error({ err }, 'RabbitMQ channel error'));
            await ch.prefetch(this.prefetchCount);
            await ch.assertExchange(this.exchange, this.exchangeType, { durable: true });
            await ch.assertQueue(this.queue, { durable: true });
            await ch.bindQueue(this.queue, this.exchange, this.routingKey);
        } catch (err) {
            this.generation++;
            await conn.close().catch(() => undefined);
            throw err;
        }
        this.channel = ch;

        await ch.consume(this.queue, async (msg: ConsumeMessage | null) => {
            if (!msg) {
                this.lost(generation, 'consumer cancelled by the broker');
                return;
            }
            this.inFlight++;
            try {
                await this.handler!(msg, ch);
            } catch (err: unknown) {
                this.log.error({ err }, 'Unhandled error in message handler');
                ch.nack(msg, false, false);
            } finally {
                this.inFlight--;
            }
        });

        this.retryCount = 0;
        this.log.info({ queue: this.queue }, 'RabbitMQ consumer started');
    }

    private lost(generation: number, reason: string): void {
        if (generation !== this.generation || this.stopped) return;
        this.generation++;
        this.log.warn({ reason }, 'RabbitMQ consumer lost; reconnecting');
        const conn = this.connection;
        this.channel = null;
        this.connection = null;
        conn?.close().catch(() => undefined);
        this.scheduleReconnect();
    }

    private scheduleReconnect(): void {
        if (this.reconnecting || this.stopped) return;
        if (this.maxRetries > 0 && this.retryCount >= this.maxRetries) {
            this.log.error({ retryCount: this.retryCount }, 'Max reconnect attempts reached');
            return;
        }

        this.reconnecting = true;
        const ceiling = Math.min(
            this.retryDelay * Math.pow(2, this.retryCount),
            MAX_RETRY_DELAY_MS,
        );
        const delay = Math.round(ceiling / 2 + Math.random() * (ceiling / 2));
        this.retryCount++;
        this.log.info({ delay, attempt: this.retryCount }, 'Scheduling RabbitMQ reconnect');

        setTimeout(async () => {
            this.reconnecting = false;
            if (this.stopped) return;
            try {
                await this.attemptConnect();
            } catch (err: unknown) {
                this.log.error({ err }, 'Reconnect attempt failed');
                this.scheduleReconnect();
            }
        }, delay);
    }
}
