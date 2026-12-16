import { test } from 'node:test';
import assert from 'node:assert/strict';
import { EventEmitter } from 'node:events';
import { ResilientAmqpConsumer, withHeartbeat } from '@launchpad/common';

class FakeChannel extends EventEmitter {
    onMessage: ((msg: unknown) => Promise<void>) | null = null;
    nacked = 0;
    async prefetch() {}
    async assertExchange() {}
    async assertQueue() {}
    async bindQueue() {}
    async consume(_queue: string, cb: (msg: unknown) => Promise<void>) {
        this.onMessage = cb;
    }
    nack() {
        this.nacked++;
    }
    async close() {
        this.emit('close');
    }
}

class FakeConnection extends EventEmitter {
    channel = new FakeChannel();
    closed = false;
    async createChannel() {
        return this.channel;
    }
    async close() {
        this.closed = true;
        this.emit('close');
    }
}

function broker() {
    const connections: FakeConnection[] = [];
    const urls: string[] = [];
    const connectFn = async (url: string) => {
        urls.push(url);
        const conn = new FakeConnection();
        connections.push(conn);
        return conn as never;
    };
    return { connections, urls, connectFn };
}

const settle = () => new Promise((r) => setTimeout(r, 30));

function consumer(connectFn: (url: string) => Promise<never>) {
    return new ResilientAmqpConsumer({
        url: 'amqp://u:p@rabbitmq:5672',
        exchange: 'auth.events',
        queue: 'user-service.auth-events',
        routingKey: 'user.created',
        retryDelay: 1,
        connectFn,
    });
}

test('a channel closed under a live connection reconnects (it used to leave the consumer dead)', async () => {
    const b = broker();
    const c = consumer(b.connectFn);
    const seen: unknown[] = [];
    await c.start(async (msg) => {
        seen.push(msg);
    });

    b.connections[0].channel.emit('close');
    await settle();

    assert.equal(b.connections.length, 2);
    assert.equal(b.connections[0].closed, true, 'the old connection is closed');
    assert.equal(c.isConnected(), true);
    await b.connections[1].channel.onMessage!({ content: Buffer.from('{}') });
    assert.equal(seen.length, 1);
    await c.stop();
});

test('a broker-side cancel (null message) reconnects', async () => {
    const b = broker();
    const c = consumer(b.connectFn);
    await c.start(async () => {});

    await b.connections[0].channel.onMessage!(null);
    await settle();

    assert.equal(b.connections.length, 2);
    await c.stop();
});

test('a closed connection reconnects once even though the channel closes too', async () => {
    const b = broker();
    const c = consumer(b.connectFn);
    await c.start(async () => {});

    b.connections[0].emit('close');
    b.connections[0].channel.emit('close');
    await settle();

    assert.equal(b.connections.length, 2);
    b.connections[0].emit('close');
    await settle();
    assert.equal(b.connections.length, 2, 'events from a replaced connection are ignored');
    await c.stop();
});

test('keeps retrying while the broker refuses connections', async () => {
    const b = broker();
    let refusals = 3;
    const flaky = async (url: string) => {
        if (b.connections.length > 0 && refusals-- > 0) throw new Error('ECONNREFUSED');
        return b.connectFn(url);
    };
    const c = consumer(flaky);
    await c.start(async () => {});

    b.connections[0].emit('close');
    await new Promise((r) => setTimeout(r, 200));

    assert.equal(b.connections.length, 2);
    assert.equal(c.isConnected(), true);
    await c.stop();
});

test('stop() does not reconnect', async () => {
    const b = broker();
    const c = consumer(b.connectFn);
    await c.start(async () => {});

    await c.stop();
    await settle();

    assert.equal(b.connections.length, 1);
});

test('the heartbeat is set unless the URL already has one', () => {
    assert.equal(withHeartbeat('amqp://h:5672', 60), 'amqp://h:5672?heartbeat=60');
    assert.equal(
        withHeartbeat('amqp://h:5672/?frameMax=0', 30),
        'amqp://h:5672/?frameMax=0&heartbeat=30',
    );
    assert.equal(withHeartbeat('amqp://h:5672?heartbeat=10', 60), 'amqp://h:5672?heartbeat=10');
    const b = broker();
    void consumer(b.connectFn).start(async () => {});
    assert.match(b.urls[0] ?? '', /heartbeat=60/);
});
