import test from 'node:test';
import assert from 'node:assert/strict';
import { registerHooks } from 'node:module';
import { pathToFileURL } from 'node:url';
import path from 'node:path';

// --- Minimal deterministic harness (no npm dependencies) ---
function deferred() {
    let resolve, reject;
    const promise = new Promise((res, rej) => {
        resolve = res;
        reject = rej;
    });
    return { promise, resolve, reject };
}

const flush = () => new Promise((r) => setImmediate(r));

let mockAxiosGet = async () => ({ status: 200 });
let mockAxiosPost = async () => ({ data: { ticket: 't_default' } });
let reactState = [];
let reactRefs = [];
let reactCleanups = [];
let stateIdx = 0;
let refIdx = 0;
let effectsQueue = [];

const fakeReact = {
    useState(init) {
        const i = stateIdx++;
        if (!(i in reactState)) reactState[i] = init;
        const set = (v) => {
            reactState[i] = typeof v === 'function' ? v(reactState[i]) : v;
        };
        return [reactState[i], set];
    },
    useRef(init) {
        const i = refIdx++;
        if (!(i in reactRefs)) reactRefs[i] = { current: init };
        return reactRefs[i];
    },
    useCallback(fn) {
        return fn;
    },
    useEffect(fn) {
        effectsQueue.push(fn);
    },
};

const fakeAxios = {
    get: (...args) => mockAxiosGet(...args),
    post: (...args) => mockAxiosPost(...args),
};

registerHooks({
    resolve(specifier, context, nextResolve) {
        if (specifier === 'react') return { url: 'data:text/javascript,export const {useState,useRef,useCallback,useEffect} = globalThis.__FAKE_REACT__;', shortCircuit: true };
        if (specifier === 'axios') return { url: 'data:text/javascript,export default globalThis.__FAKE_AXIOS__;', shortCircuit: true };
        return nextResolve(specifier, context);
    },
});

globalThis.__FAKE_REACT__ = fakeReact;
globalThis.__FAKE_AXIOS__ = fakeAxios;

const hookPath = pathToFileURL(path.resolve('frontend/src/hooks/useWebSocket.js')).href;
const { default: useWebSocket, WS_STATUS } = await import(hookPath);

class FakeWebSocket {
    static OPEN = 1;
    static CONNECTING = 0;
    static CLOSED = 3;
    static instances = [];
    constructor(url) {
        this.url = url;
        this.readyState = FakeWebSocket.CONNECTING;
        this.closed = false;
        this.onopen = null;
        this.onmessage = null;
        this.onclose = null;
        this.onerror = null;
        FakeWebSocket.instances.push(this);
    }
    triggerOpen() {
        this.readyState = FakeWebSocket.OPEN;
        this.onopen?.();
    }
    triggerClose() {
        this.readyState = FakeWebSocket.CLOSED;
        this.onclose?.();
    }
    triggerMessage(data) {
        this.onmessage?.({ data: JSON.stringify(data) });
    }
    close() {
        this.closed = true;
        this.readyState = FakeWebSocket.CLOSED;
    }
}

function createFakeTimers() {
    let nextId = 1;
    const timers = new Map();
    const origSet = globalThis.setTimeout;
    const origClear = globalThis.clearTimeout;
    globalThis.setTimeout = (fn, delay = 0) => {
        const id = nextId++;
        timers.set(id, { fn, delay });
        return id;
    };
    globalThis.clearTimeout = (id) => {
        timers.delete(id);
    };
    return {
        timers,
        runNext() {
            const first = timers.entries().next();
            if (first.done) return null;
            const [id, entry] = first.value;
            timers.delete(id);
            entry.fn();
            return entry.delay;
        },
        runAllZero() {
            for (const [id, entry] of [...timers.entries()]) {
                if (entry.delay === 0) {
                    timers.delete(id);
                    entry.fn();
                }
            }
        },
        restore() {
            globalThis.setTimeout = origSet;
            globalThis.clearTimeout = origClear;
        },
    };
}

function resetHarness() {
    reactState = [];
    reactRefs = [];
    reactCleanups = [];
    stateIdx = 0;
    refIdx = 0;
    effectsQueue = [];
    FakeWebSocket.instances = [];
    globalThis.WebSocket = FakeWebSocket;
}

function mountHook(onMessage = () => {}) {
    stateIdx = 0;
    refIdx = 0;
    effectsQueue = [];
    const status = useWebSocket('ws://127.0.0.1:18766/ws', '/api/status', '/api/ws/ticket', onMessage);
    for (const ef of effectsQueue) {
        const cleanup = ef();
        if (typeof cleanup === 'function') reactCleanups.push(cleanup);
    }
    return {
        getStatus: () => reactState[0],
        // reactRefs: [0]=ws, [1]=reconnectAttempt, [2]=reconnectTimer, [3]=isUnmounting, [4]=isConnecting, [5]=attemptIdRef, [6]=onMessageRef, [7]=connectRef
        refs: reactRefs,
        unmount: () => {
            for (const c of reactCleanups.splice(0)) c();
        },
        initialStatus: status,
    };
}

test('1 & 2: 10 simultaneous connect calls during pending health/ticket produce only one attempt and one WebSocket', async () => {
    resetHarness();
    const ft = createFakeTimers();
    try {
        const hDef = deferred();
        const tDef = deferred();
        let healthCalls = 0;
        let ticketCalls = 0;
        mockAxiosGet = () => { healthCalls++; return hDef.promise; };
        mockAxiosPost = () => { ticketCalls++; return tDef.promise; };

        const h = mountHook();
        // Fire 10 simultaneous connect calls while health is pending
        for (let i = 0; i < 10; i++) h.refs[7].current();
        await flush();
        assert.equal(healthCalls, 1);

        hDef.resolve({ status: 200 });
        await flush();
        // Fire 10 more simultaneous connect calls while ticket is pending
        for (let i = 0; i < 10; i++) h.refs[7].current();
        assert.equal(ticketCalls, 1);

        tDef.resolve({ data: { ticket: 'tok_1' } });
        await flush();
        assert.equal(FakeWebSocket.instances.length, 1);
        assert.match(FakeWebSocket.instances[0].url, /ticket=tok_1$/);
    } finally {
        ft.restore();
    }
});

test('3, 4 & 5: failed health and failed ticket release guard, and subsequent retry succeeds', async () => {
    resetHarness();
    const ft = createFakeTimers();
    try {
        let mode = 'fail_health';
        mockAxiosGet = async () => {
            if (mode === 'fail_health') throw new Error('down');
            return { status: 200 };
        };
        mockAxiosPost = async () => {
            if (mode === 'fail_ticket') throw new Error('401');
            return { data: { ticket: 'fresh_tok' } };
        };

        const h = mountHook();
        ft.runAllZero();
        await flush();
        assert.equal(h.refs[4].current, false); // isConnecting released

        mode = 'fail_ticket';
        ft.runNext();
        await flush();
        // handleReconnect() transitions immediately to CONNECTING while scheduling retry
        assert.equal(h.getStatus(), WS_STATUS.CONNECTING);
        assert.equal(h.refs[4].current, false);

        mode = 'ok';
        ft.runNext();
        await flush();
        assert.equal(FakeWebSocket.instances.length, 1);
        FakeWebSocket.instances[0].triggerOpen();
        assert.equal(h.getStatus(), WS_STATUS.OPEN);
    } finally {
        ft.restore();
    }
});

test('6 & 8: unmount during in-flight request creates no socket and old finally cannot clear newer guard', async () => {
    resetHarness();
    const ft = createFakeTimers();
    try {
        const h1 = deferred();
        const t1 = deferred();
        mockAxiosGet = () => h1.promise;
        mockAxiosPost = () => t1.promise;

        const h = mountHook();
        ft.runAllZero();
        await flush();
        assert.equal(h.refs[4].current, true);

        // Unmount while health is in flight, then resolve late
        h.unmount();
        // Simulate a newer mount starting a fresh attempt
        h.refs[3].current = false;
        h.refs[4].current = true;
        const newAttemptId = ++h.refs[5].current;

        h1.resolve({ status: 200 });
        t1.resolve({ data: { ticket: 'late_tok' } });
        await flush();

        assert.equal(FakeWebSocket.instances.length, 0);
        // Newer attempt guard MUST remain intact
        assert.equal(h.refs[5].current, newAttemptId);
        assert.equal(h.refs[4].current, true);
    } finally {
        ft.restore();
    }
});

test('7 & 9 & 10: stale socket cannot corrupt newer socket, reconnect gets fresh ticket, onopen clears timer', async () => {
    resetHarness();
    const ft = createFakeTimers();
    try {
        let ticketSeq = 0;
        mockAxiosGet = async () => ({ status: 200 });
        mockAxiosPost = async () => ({ data: { ticket: `tok_${++ticketSeq}` } });

        const messages = [];
        const h = mountHook((m) => messages.push(m));
        ft.runAllZero();
        await flush();
        const ws1 = FakeWebSocket.instances[0];
        ws1.triggerOpen();
        assert.equal(h.getStatus(), WS_STATUS.OPEN);

        // Close ws1 -> triggers reconnect with fresh ticket tok_2
        ws1.triggerClose();
        ft.runNext();
        await flush();
        assert.equal(FakeWebSocket.instances.length, 2);
        const ws2 = FakeWebSocket.instances[1];
        assert.match(ws2.url, /ticket=tok_2$/);

        // Plant a stray reconnect timer and confirm ws2.onopen clears it
        h.refs[2].current = setTimeout(() => {}, 5000);
        ws2.triggerOpen();
        assert.equal(h.getStatus(), WS_STATUS.OPEN);
        assert.equal(h.refs[2].current, null);

        // Stale ws1 events MUST be ignored
        ws1.triggerMessage({ stale: true });
        ws1.triggerClose();
        assert.equal(h.getStatus(), WS_STATUS.OPEN);
        assert.equal(messages.length, 0);
        assert.equal(h.refs[0].current, ws2);
    } finally {
        ft.restore();
    }
});

test('11 & 12: repeated backend failures produce no duplicate timers and cap backoff at 30s', async () => {
    resetHarness();
    const ft = createFakeTimers();
    try {
        mockAxiosGet = async () => { throw new Error('offline'); };
        const h = mountHook();
        ft.runAllZero();
        await flush();

        const delays = [];
        for (let i = 0; i < 8; i++) {
            assert.ok(ft.timers.size <= 1, `Expected at most 1 pending timer, got ${ft.timers.size}`);
            const d = ft.runNext();
            delays.push(d);
            await flush();
        }
        assert.deepEqual(delays, [1000, 2000, 4000, 8000, 16000, 30000, 30000, 30000]);
        assert.equal(h.getStatus(), WS_STATUS.RECOVERING);
    } finally {
        ft.restore();
    }
});
