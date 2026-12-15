/**
 * Host service of @trisetide/trickster-contraption.
 *
 * One service owns the CLI binary lifetime, the NDJSON watch child, managed
 * publication through Daybreak-Sentinel, standalone session delivery, the
 * durable state document, and the settings page Remote API.
 *
 * @module @trisetide/trickster-contraption/service
 */
var __runInitializers = (this && this.__runInitializers) || function (thisArg, initializers, value) {
    var useValue = arguments.length > 2;
    for (var i = 0; i < initializers.length; i++) {
        value = useValue ? initializers[i].call(thisArg, value) : initializers[i].call(thisArg);
    }
    return useValue ? value : void 0;
};
var __esDecorate = (this && this.__esDecorate) || function (ctor, descriptorIn, decorators, contextIn, initializers, extraInitializers) {
    function accept(f) { if (f !== void 0 && typeof f !== "function") throw new TypeError("Function expected"); return f; }
    var kind = contextIn.kind, key = kind === "getter" ? "get" : kind === "setter" ? "set" : "value";
    var target = !descriptorIn && ctor ? contextIn["static"] ? ctor : ctor.prototype : null;
    var descriptor = descriptorIn || (target ? Object.getOwnPropertyDescriptor(target, contextIn.name) : {});
    var _, done = false;
    for (var i = decorators.length - 1; i >= 0; i--) {
        var context = {};
        for (var p in contextIn) context[p] = p === "access" ? {} : contextIn[p];
        for (var p in contextIn.access) context.access[p] = contextIn.access[p];
        context.addInitializer = function (f) { if (done) throw new TypeError("Cannot add initializers after decoration has completed"); extraInitializers.push(accept(f || null)); };
        var result = (0, decorators[i])(kind === "accessor" ? { get: descriptor.get, set: descriptor.set } : descriptor[key], context);
        if (kind === "accessor") {
            if (result === void 0) continue;
            if (result === null || typeof result !== "object") throw new TypeError("Object expected");
            if (_ = accept(result.get)) descriptor.get = _;
            if (_ = accept(result.set)) descriptor.set = _;
            if (_ = accept(result.init)) initializers.unshift(_);
        }
        else if (_ = accept(result)) {
            if (kind === "field") initializers.unshift(_);
            else descriptor[key] = _;
        }
    }
    if (target) Object.defineProperty(target, contextIn.name, descriptor);
    done = true;
};
import { spawn } from 'node:child_process';
import { join } from 'node:path';
import { createInterface } from 'node:readline';
import { brandString } from '@deepseek-ai/dsh-brand';
import { Remote, RemoteError, TypertRemoteService } from '@deepseek-ai/dsh-typert-protocol';
import { createNodeBinaryIO } from "./binary.js";
import { DEFAULT_BATCH_MS, DEFAULT_MAX_DELIVERIES, DEFAULT_MAX_PENDING, DEFAULT_MAX_WAIT_MS, DEFAULT_REQUIRED_CLI_VERSION, KIND_DEFINITIONS, KIND_MESSAGE, KIND_NOTICE, MAX_EVENT_BYTES, PLUGIN_ID, SOURCE, } from "./constants.js";
import { probeCliStatus } from "./mcp.js";
import { TricksterCredentials } from "./credentials.js";
import { TricksterContraptionError } from "./errors.js";
import { TricksterStore } from "./state.js";
import { buildEventContent, dedupeKeyOf, eventKindOf, eventSummary, parseWatchLine } from "./inbound.js";
/** Message shown whenever managed mode is requested without Daybreak-Sentinel. */
const MANAGED_UNAVAILABLE = 'Daybreak-Sentinel 未挂载：托管模式不可用（不投递、不降级）';
/** Apply documented defaults to a plugin config. */
export function resolveConfig(config) {
    return {
        stateDir: config.stateDir,
        ...(config.cliBin === undefined ? {} : { cliBin: config.cliBin }),
        requiredCliVersion: config.requiredCliVersion ?? DEFAULT_REQUIRED_CLI_VERSION,
        batchMs: config.batchMs ?? DEFAULT_BATCH_MS,
        maxWaitMs: config.maxWaitMs ?? DEFAULT_MAX_WAIT_MS,
        maxPending: config.maxPending ?? DEFAULT_MAX_PENDING,
        maxDeliveries: config.maxDeliveries ?? DEFAULT_MAX_DELIVERIES,
    };
}
function errorMessage(error) {
    return error instanceof Error ? error.message : String(error);
}
function conversationOf(event) {
    return event.conversationId === '' ? undefined : event.conversationId;
}
/** Build the two managed kind registrations. */
export function managedKindRegistrations() {
    return KIND_DEFINITIONS.map(definition => ({
        kind: definition.kind,
        nameZh: definition.nameZh,
        description: definition.description,
        activeByDefault: true,
        ttlMs: 600_000,
        maxBytes: MAX_EVENT_BYTES,
        maxQueueDepth: 64,
    }));
}
/** Register both managed kinds on one sentinel and return their disposers. */
export function registerManagedKinds(gate) {
    return managedKindRegistrations().map(registration => gate.registerContextKind(registration));
}
/**
 * Route normalized events to Daybreak-Sentinel (managed) or sessions
 * (standalone). Acknowledgement is granted only after every delivery succeeded.
 */
export class EventRouter {
    options;
    now;
    /** @param options - sinks, durable document, and caps. */
    constructor(options) {
        this.options = options;
        this.now = options.now ?? (() => Date.now());
    }
    async markAcked(event, ack) {
        await this.options.store.setLastAckedEventId(event.eventId);
        await this.options.store.setHealth({ lastError: null });
        ack(event.eventId);
    }
    requestFor(event, sessionId, attempt) {
        return {
            requestId: brandString('trickster-contraption:' + event.eventId + ':' + sessionId + ':' + String(attempt)),
            sessionId: brandString(sessionId),
            mode: 'queue',
            content: buildEventContent(event),
        };
    }
    pendingFor(event, sessionId) {
        const stamp = this.now();
        return {
            id: event.eventId + ':' + sessionId,
            eventId: event.eventId,
            kind: eventKindOf(event),
            sessionId,
            event,
            createdAt: stamp,
            attempts: 0,
            nextAttemptAt: stamp + this.options.batchMs,
        };
    }
    /**
     * Route one deliverable event.
     * @param event - normalized message or notice.
     * @param ack - called only after a successful publication or delivery.
     */
    async handle(event, ack) {
        const mode = this.options.mode();
        try {
            if (mode === 'managed')
                return await this.handleManaged(event, ack);
            return await this.handleStandalone(event, ack);
        }
        catch (error) {
            const message = errorMessage(error);
            await this.options.store.setHealth({ lastError: message });
            this.options.onError?.(message);
            return { acked: false, delivered: 0, queued: 0, dropped: 0, error: message };
        }
    }
    async handleManaged(event, ack) {
        const gate = this.options.gate();
        if (gate === undefined) {
            await this.options.store.setHealth({ lastError: MANAGED_UNAVAILABLE });
            this.options.onError?.(MANAGED_UNAVAILABLE);
            return { acked: false, delivered: 0, queued: 0, dropped: 0, error: MANAGED_UNAVAILABLE };
        }
        if (gate.ready !== undefined)
            await gate.ready;
        const conversation = conversationOf(event);
        await gate.publish({
            kind: eventKindOf(event),
            source: SOURCE,
            summary: eventSummary(event),
            params: event,
            content: buildEventContent(event),
            active: true,
            dedupeKey: dedupeKeyOf(event),
            origin: {
                plugin: PLUGIN_ID,
                channel: 'ayla',
                ...(conversation === undefined ? {} : { conversation }),
            },
        });
        await this.markAcked(event, ack);
        return { acked: true, delivered: 1, queued: 0, dropped: 0 };
    }
    async handleStandalone(event, ack) {
        const controller = this.options.controller();
        if (controller === undefined) {
            const message = 'sessionController 未挂载：无法投递 Ayla 入站事件';
            await this.options.store.setHealth({ lastError: message });
            this.options.onError?.(message);
            return { acked: false, delivered: 0, queued: 0, dropped: 0, error: message };
        }
        const state = await this.options.store.read();
        const kind = eventKindOf(event);
        const targets = state.subscriptions.filter(subscription => subscription.enabled && (subscription.kinds.length === 0 || subscription.kinds.includes(kind)));
        if (targets.length === 0) {
            // Deliberately unsubscribed: advance the cursor rather than replay forever.
            await this.markAcked(event, ack);
            return { acked: true, delivered: 0, queued: 0, dropped: 0 };
        }
        let delivered = 0;
        const failures = [];
        for (const subscription of targets) {
            try {
                await controller.prompt(this.requestFor(event, subscription.sessionId, 0), this.options.signal);
                delivered += 1;
            }
            catch (error) {
                failures.push(this.pendingFor(event, subscription.sessionId));
                this.options.onError?.(errorMessage(error));
            }
        }
        if (failures.length === 0) {
            await this.markAcked(event, ack);
            return { acked: true, delivered, queued: 0, dropped: 0 };
        }
        const dropped = await this.options.store.addPendingMany(failures, this.options.maxDeliveries);
        const message = 'Ayla 入站投递失败：' + String(failures.length) + ' 个会话待重试';
        await this.options.store.setHealth({ lastError: message });
        return { acked: false, delivered, queued: failures.length, dropped, error: message };
    }
    /**
     * Retry due standalone deliveries. Acknowledges an event once its last
     * queued delivery succeeds.
     * @param ack - acknowledgement sink shared with {@link handle}.
     */
    async drain(ack) {
        const controller = this.options.controller();
        if (controller === undefined)
            return;
        const state = await this.options.store.read();
        const due = state.pendingDeliveries.filter(delivery => delivery.nextAttemptAt <= this.now());
        for (const delivery of due) {
            if (delivery.event.type === 'resume')
                continue;
            try {
                await controller.prompt(this.requestFor(delivery.event, delivery.sessionId, delivery.attempts + 1), this.options.signal);
                await this.options.store.removePending([delivery.id]);
                const after = await this.options.store.read();
                if (!after.pendingDeliveries.some(candidate => candidate.eventId === delivery.eventId)) {
                    await this.options.store.setLastAckedEventId(delivery.eventId);
                    ack(delivery.eventId);
                    await this.options.store.setHealth({ lastError: null });
                }
            }
            catch (error) {
                const detail = errorMessage(error);
                const attempts = delivery.attempts + 1;
                await this.options.store.updatePending({
                    ...delivery,
                    attempts,
                    lastError: detail,
                    nextAttemptAt: this.now() + Math.min(30_000, this.options.batchMs * 2 ** attempts),
                });
                await this.options.store.setHealth({ lastError: detail });
                this.options.onError?.(detail);
            }
        }
    }
}
/** Build the public settings snapshot; never includes the password. */
export function buildConfigView(state, managerAvailable, secretConfigured) {
    return {
        baseUrl: state.config.baseUrl,
        username: state.config.username,
        mode: state.mode,
        managerAvailable,
        secretConfigured,
    };
}
/** Resolve a requested mode against manager availability without downgrading. */
export function resolveEffectiveMode(requested, managerAvailable) {
    if (requested === 'managed' && !managerAvailable)
        return { mode: 'managed', error: MANAGED_UNAVAILABLE };
    return { mode: requested };
}
function defaultSpawnWatch(binary, args, options) {
    return spawn(binary.command, [...args], {
        cwd: options.cwd,
        env: { ...process.env, ...options.env },
        stdio: ['pipe', 'pipe', 'pipe'],
        windowsHide: true,
    });
}
function fail(error) {
    if (error instanceof TricksterContraptionError) {
        throw new RemoteError(`tricksterContraption/${error.code}`, error.message, error.details);
    }
    throw error;
}
function parseCliError(output) {
    for (const line of [...output.split(/\r?\n/u)].reverse()) {
        const trimmed = line.trim();
        if (trimmed === '')
            continue;
        try {
            const parsed = JSON.parse(trimmed);
            if (typeof parsed !== 'object' || parsed === null)
                continue;
            const record = parsed;
            const message = typeof record['message'] === 'string' ? record['message'] : undefined;
            const code = typeof record['code'] === 'string' ? record['code'] : undefined;
            if (message !== undefined)
                return code === undefined ? message : code + ': ' + message;
        }
        catch {
            // Not JSON; keep scanning.
        }
    }
    return undefined;
}
/**
 * Host-side Trickster-Contraption service.
 */
let TricksterContraption = (() => {
    let _classSuper = TypertRemoteService;
    let _instanceExtraInitializers = [];
    let _listSessions_decorators;
    let _state_decorators;
    let _getConfig_decorators;
    let _setConfig_decorators;
    let _setSecret_decorators;
    let _login_decorators;
    let _getStatus_decorators;
    let _setMode_decorators;
    let _upsertSubscription_decorators;
    let _deleteSubscription_decorators;
    return class TricksterContraption extends _classSuper {
        static {
            const _metadata = typeof Symbol === "function" && Symbol.metadata ? Object.create(_classSuper[Symbol.metadata] ?? null) : void 0;
            _listSessions_decorators = [Remote('listSessions')];
            _state_decorators = [Remote('state')];
            _getConfig_decorators = [Remote('getConfig')];
            _setConfig_decorators = [Remote('setConfig')];
            _setSecret_decorators = [Remote('setSecret')];
            _login_decorators = [Remote('login')];
            _getStatus_decorators = [Remote('getStatus')];
            _setMode_decorators = [Remote('setMode')];
            _upsertSubscription_decorators = [Remote('upsertSubscription')];
            _deleteSubscription_decorators = [Remote('deleteSubscription')];
            __esDecorate(this, null, _listSessions_decorators, { kind: "method", name: "listSessions", static: false, private: false, access: { has: obj => "listSessions" in obj, get: obj => obj.listSessions }, metadata: _metadata }, null, _instanceExtraInitializers);
            __esDecorate(this, null, _state_decorators, { kind: "method", name: "state", static: false, private: false, access: { has: obj => "state" in obj, get: obj => obj.state }, metadata: _metadata }, null, _instanceExtraInitializers);
            __esDecorate(this, null, _getConfig_decorators, { kind: "method", name: "getConfig", static: false, private: false, access: { has: obj => "getConfig" in obj, get: obj => obj.getConfig }, metadata: _metadata }, null, _instanceExtraInitializers);
            __esDecorate(this, null, _setConfig_decorators, { kind: "method", name: "setConfig", static: false, private: false, access: { has: obj => "setConfig" in obj, get: obj => obj.setConfig }, metadata: _metadata }, null, _instanceExtraInitializers);
            __esDecorate(this, null, _setSecret_decorators, { kind: "method", name: "setSecret", static: false, private: false, access: { has: obj => "setSecret" in obj, get: obj => obj.setSecret }, metadata: _metadata }, null, _instanceExtraInitializers);
            __esDecorate(this, null, _login_decorators, { kind: "method", name: "login", static: false, private: false, access: { has: obj => "login" in obj, get: obj => obj.login }, metadata: _metadata }, null, _instanceExtraInitializers);
            __esDecorate(this, null, _getStatus_decorators, { kind: "method", name: "getStatus", static: false, private: false, access: { has: obj => "getStatus" in obj, get: obj => obj.getStatus }, metadata: _metadata }, null, _instanceExtraInitializers);
            __esDecorate(this, null, _setMode_decorators, { kind: "method", name: "setMode", static: false, private: false, access: { has: obj => "setMode" in obj, get: obj => obj.setMode }, metadata: _metadata }, null, _instanceExtraInitializers);
            __esDecorate(this, null, _upsertSubscription_decorators, { kind: "method", name: "upsertSubscription", static: false, private: false, access: { has: obj => "upsertSubscription" in obj, get: obj => obj.upsertSubscription }, metadata: _metadata }, null, _instanceExtraInitializers);
            __esDecorate(this, null, _deleteSubscription_decorators, { kind: "method", name: "deleteSubscription", static: false, private: false, access: { has: obj => "deleteSubscription" in obj, get: obj => obj.deleteSubscription }, metadata: _metadata }, null, _instanceExtraInitializers);
            if (_metadata) Object.defineProperty(this, Symbol.metadata, { enumerable: true, configurable: true, writable: true, value: _metadata });
        }
        /** Prerequisite services. Daybreak-Sentinel and session-controller are injected dynamically. */
        static inject = ['credentials'];
        /** Resolves after the state document opens and the watch child starts. */
        ready = __runInitializers(this, _instanceExtraInitializers);
        config;
        store;
        credentials;
        router;
        lifetime = new AbortController();
        binary;
        packageRoot;
        run;
        spawnWatch;
        kindDisposers = [];
        chain = { current: Promise.resolve() };
        gate;
        controller;
        sessionQuery;
        mode = 'standalone';
        child;
        lastAckedEventId = null;
        status;
        restartTimer;
        drainTimer;
        restoreAttempt = 0;
        invalidLines = 0;
        lastError;
        closed = false;
        /**
         * @param ctx - Host context carrying credentials.
         * @param config - state directory, CLI path, and queue bounds.
         * @param deps - resolved CLI and test overrides.
         */
        constructor(ctx, config, deps = {}) {
            super(ctx, 'tricksterContraption', { namespace: 'tricksterContraption' });
            this.config = config;
            this.store = new TricksterStore(config.stateDir, {
                maxPending: config.maxPending,
                maxDeliveries: config.maxDeliveries,
            });
            this.credentials = new TricksterCredentials(ctx);
            this.binary = deps.binary;
            this.packageRoot = deps.packageRoot ?? process.cwd();
            this.run = deps.run ?? createNodeBinaryIO(this.packageRoot).run;
            this.spawnWatch = deps.spawnWatch ?? defaultSpawnWatch;
            this.status = deps.initialStatus;
            this.router = new EventRouter({
                store: this.store,
                mode: () => this.mode,
                gate: () => this.gate,
                controller: () => this.controller,
                maxDeliveries: config.maxDeliveries,
                batchMs: config.batchMs,
                signal: this.lifetime.signal,
                onError: (message) => { this.lastError = message; },
            });
            this.ready = this.bootstrap();
        }
        /** @internal Stop the service lifetime. */
        dispose() {
            this.closed = true;
            this.lifetime.abort();
        }
        enqueue(task) {
            const next = this.chain.current.then(task);
            this.chain.current = next.then(() => undefined, () => undefined);
            return next;
        }
        async bootstrap() {
            await this.store.ready;
            const state = await this.store.read();
            this.mode = state.mode;
            this.lastAckedEventId = state.lastAckedEventId;
            this.controller = this.ctx.get('sessionController');
            this.sessionQuery = this.ctx.get('sessionQuery');
            if (this.status !== undefined) {
                await this.store.setHealth({
                    cliReady: true,
                    loggedIn: this.status.loggedIn,
                    connected: this.status.connected,
                    lastError: null,
                });
            }
            this.ctx.inject(['daybreakSentinel'], (scope) => {
                const gate = scope.get('daybreakSentinel');
                if (gate === undefined)
                    return;
                this.gate = gate;
                let disposed = false;
                void (async () => {
                    try {
                        if (gate.ready !== undefined)
                            await gate.ready;
                        if (disposed || this.gate !== gate)
                            return;
                        if (this.mode === 'managed')
                            this.registerKinds();
                        await this.enqueue(() => this.router.drain((eventId) => this.writeAck(eventId)));
                    }
                    catch (error) {
                        this.lastError = errorMessage(error);
                    }
                })();
                return () => {
                    disposed = true;
                    this.detachGate(gate);
                };
            });
            this.ctx.inject(['sessionController'], (scope) => {
                this.controller = scope.get('sessionController');
                return () => { this.controller = undefined; };
            });
            this.ctx.inject(['sessionQuery'], (scope) => {
                this.sessionQuery = scope.get('sessionQuery');
                return () => { this.sessionQuery = undefined; };
            });
            if (this.mode === 'managed') {
                setTimeout(() => {
                    if (this.closed || this.gate !== undefined)
                        return;
                    this.lastError = MANAGED_UNAVAILABLE;
                    void this.store.setHealth({ lastError: MANAGED_UNAVAILABLE }).catch(() => { });
                }, 0).unref?.();
            }
            this.startWatcher();
            this.drainTimer = setInterval(() => {
                void this.enqueue(() => this.router.drain((eventId) => this.writeAck(eventId))).catch((error) => {
                    this.lastError = errorMessage(error);
                });
            }, Math.max(250, this.config.batchMs));
            this.lifetime.signal.addEventListener('abort', () => { this.teardown(); }, { once: true });
        }
        teardown() {
            if (this.drainTimer !== undefined)
                clearInterval(this.drainTimer);
            this.drainTimer = undefined;
            if (this.restartTimer !== undefined)
                clearTimeout(this.restartTimer);
            this.restartTimer = undefined;
            const child = this.child;
            this.child = undefined;
            if (child !== undefined) {
                try {
                    child.kill();
                }
                catch { /* the child may already be gone */ }
            }
            this.disposeKinds();
        }
        detachGate(gate) {
            if (this.gate !== gate)
                return;
            this.disposeKinds();
            this.gate = undefined;
            if (this.mode === 'managed') {
                this.lastError = 'Daybreak-Sentinel 已不可用：托管模式已暂停（保留状态，不降级）';
                void this.store.setHealth({ lastError: this.lastError }).catch(() => { });
            }
        }
        registerKinds() {
            const gate = this.gate;
            if (gate === undefined || this.kindDisposers.length > 0)
                return;
            try {
                this.kindDisposers.push(...registerManagedKinds(gate));
            }
            catch (error) {
                this.disposeKinds();
                this.lastError = errorMessage(error);
            }
        }
        disposeKinds() {
            const disposers = this.kindDisposers.splice(0);
            for (const dispose of disposers.reverse()) {
                try {
                    dispose();
                }
                catch { /* disposal is best-effort */ }
            }
        }
        /**
         * Restart the watcher after the CLI configuration changes.
         *
         * The watch process resolves its base URL once at start; a watcher launched
         * before login points at the CLI default (127.0.0.1:8100) forever otherwise.
         */
        restartWatcher() {
            const child = this.child;
            this.child = undefined;
            if (child !== undefined) {
                child.removeAllListeners();
                child.stdout.removeAllListeners();
                child.stderr.removeAllListeners();
                child.kill();
            }
            this.startWatcher();
        }
        startWatcher() {
            const binary = this.binary;
            if (binary === undefined || this.closed)
                return;
            const args = [...binary.prefixArgs, 'watch', '--json'];
            let child;
            try {
                child = this.spawnWatch(binary, args, {
                    cwd: this.packageRoot,
                    env: this.childEnv(),
                });
            }
            catch (error) {
                this.lastError = errorMessage(error);
                return;
            }
            this.child = child;
            const lines = createInterface({ input: child.stdout });
            lines.on('line', (line) => {
                void this.enqueue(() => this.handleWatchLine(line)).catch((error) => {
                    this.lastError = errorMessage(error);
                });
            });
            child.stderr.on('data', (chunk) => {
                const text = String(chunk).trim();
                if (text !== '')
                    this.lastError = text.slice(0, 500);
            });
            child.once('spawn', () => {
                this.restoreAttempt = 0;
                void this.store.setHealth({ connected: true, lastError: null }).catch(() => { });
            });
            child.on('error', (error) => { this.lastError = errorMessage(error); });
            child.on('exit', () => {
                this.child = undefined;
                if (this.closed)
                    return;
                void this.store.setHealth({ connected: false }).catch(() => { });
                this.scheduleRestart();
            });
        }
        scheduleRestart() {
            if (this.closed || this.restartTimer !== undefined)
                return;
            const delay = Math.min(30_000, 1_000 * 2 ** this.restoreAttempt);
            this.restoreAttempt += 1;
            this.restartTimer = setTimeout(() => {
                this.restartTimer = undefined;
                this.startWatcher();
            }, delay);
            this.restartTimer.unref?.();
        }
        writeAck(eventId) {
            const child = this.child;
            if (child === undefined || child.stdin.destroyed)
                return;
            child.stdin.write(JSON.stringify({ type: 'ack', eventId }) + '\n');
        }
        async handleWatchLine(line) {
            if (Buffer.byteLength(line, 'utf8') > MAX_EVENT_BYTES) {
                this.invalidLines += 1;
                const message = '收到超过 MAX_EVENT_BYTES 的 Ayla 事件，整条拒绝（未截断）';
                this.lastError = message;
                await this.store.setHealth({ lastError: message });
                return;
            }
            const parsed = parseWatchLine(line);
            if (parsed === undefined) {
                this.invalidLines += 1;
                const message = '收到无法解析的 Ayla 事件行，已丢弃';
                this.lastError = message;
                await this.store.setHealth({ lastError: message });
                return;
            }
            const event = parsed;
            if (event.type === 'resume') {
                await this.onResume(event);
                return;
            }
            const result = await this.router.handle(event, (eventId) => this.writeAck(eventId));
            if (result.acked) {
                this.lastAckedEventId = event.eventId;
                this.lastError = undefined;
            }
            else if (result.error !== undefined) {
                this.lastError = result.error;
            }
        }
        async onResume(event) {
            this.lastError = undefined;
            await this.store.setHealth({ connected: true, lastError: null });
            if (event.lastSeq > 0 && this.lastAckedEventId === null)
                this.lastAckedEventId = String(event.lastSeq);
        }
        /** Environment every CLI child needs: isolated config plus a writable TEMP. */
        childEnv() {
            const tmp = join(this.config.stateDir, 'cli', 'tmp', 'run-' + String(process.pid));
            return {
                AYLA_CONFIG_DIR: join(this.config.stateDir, 'cli'),
                TEMP: tmp,
                TMP: tmp,
            };
        }
        async currentStatus() {
            const state = await this.store.read();
            const binary = this.binary;
            let cliStatus = this.status;
            let probeFailed = false;
            if (binary !== undefined) {
                try {
                    cliStatus = await probeCliStatus(binary, this.run, this.childEnv());
                    this.status = cliStatus;
                    await this.store.setHealth({
                        cliReady: true,
                        loggedIn: cliStatus.loggedIn,
                        connected: cliStatus.connected,
                        lastError: null,
                    });
                    this.lastError = undefined;
                }
                catch (error) {
                    probeFailed = true;
                    this.lastError = errorMessage(error);
                    await this.store.setHealth({ cliReady: false, lastError: this.lastError });
                }
            }
            const mcpServer = binary === undefined || probeFailed ? 'failed' : cliStatus === undefined ? 'starting' : 'ready';
            return {
                ...(cliStatus === undefined ? {} : { version: cliStatus.version }),
                loggedIn: cliStatus?.loggedIn ?? state.health.loggedIn,
                connected: cliStatus?.connected ?? state.health.connected,
                baseUrl: state.config.baseUrl,
                mode: this.mode,
                managerAvailable: this.gate !== undefined,
                mcpServer,
                ...(binary === undefined ? {} : { cliSource: binary.source }),
                ...(this.lastError === undefined ? {} : { lastError: this.lastError }),
                malformedLines: this.invalidLines,
            };
        }
        async configView() {
            const state = await this.store.read();
            const secretConfigured = await this.credentials.has();
            return buildConfigView(state, this.gate !== undefined, secretConfigured);
        }
        /** Read optional session titles; failures degrade to untitled rows. */
        async titleLookup(sessionIds) {
            const titles = new Map();
            if (this.sessionQuery === undefined || sessionIds.length === 0)
                return titles;
            try {
                const snapshots = await this.sessionQuery.readTitleSnapshots(sessionIds.map(id => brandString(id)), this.lifetime.signal);
                for (const snapshot of snapshots) {
                    if (snapshot.status === 'fulfilled' && snapshot.value?.title !== undefined) {
                        titles.set(snapshot.sessionId, snapshot.value.title.title);
                    }
                }
            }
            catch {
                // Titles are decorative; listing still succeeds without them.
            }
            return titles;
        }
        /** List selectable DSH sessions for the subscription editor. */
        async listSessions() {
            try {
                const query = this.sessionQuery;
                if (query !== undefined) {
                    let records;
                    try {
                        records = await query.listSessions(this.lifetime.signal);
                    }
                    catch {
                        records = [];
                    }
                    if (records.length > 0) {
                        const selectable = records.filter(record => record.header.origin !== 'subagent');
                        const titles = await this.titleLookup(selectable.map(record => record.header.id));
                        return selectable.map((record) => {
                            const title = titles.get(record.header.id);
                            return {
                                sessionId: record.header.id,
                                ...(title === undefined ? {} : { title }),
                                running: record.live,
                                blank: !record.persisted,
                                ...(record.header.cwd === undefined ? {} : { cwd: record.header.cwd }),
                            };
                        });
                    }
                }
                const controller = this.controller;
                if (controller?.list !== undefined) {
                    let items;
                    try {
                        items = (await controller.list({}, this.lifetime.signal)).items;
                    }
                    catch {
                        return [];
                    }
                    const titles = await this.titleLookup(items.map(item => item.sessionId));
                    return items.map((item) => {
                        const title = titles.get(item.sessionId);
                        return {
                            sessionId: item.sessionId,
                            ...(title === undefined ? {} : { title }),
                            running: item.running,
                            blank: item.blank,
                            ...(item.cwd === undefined ? {} : { cwd: item.cwd }),
                        };
                    });
                }
                return [];
            }
            catch {
                // A disconnected controller must not break the settings page.
                return [];
            }
        }
        /** Read one settings snapshot. */
        async state() {
            try {
                const state = await this.store.read();
                const secretConfigured = await this.credentials.has();
                return {
                    ...buildConfigView(state, this.gate !== undefined, secretConfigured),
                    pendingDeliveries: state.pendingDeliveries.length,
                    health: state.health,
                    lastAckedEventId: state.lastAckedEventId,
                    subscriptions: state.subscriptions,
                };
            }
            catch (error) {
                fail(error);
            }
        }
        /** Read the non-secret settings; the password is never returned. */
        async getConfig() {
            try {
                return await this.configView();
            }
            catch (error) {
                fail(error);
            }
        }
        /** Write the backend URL and account name. */
        async setConfig(input) {
            try {
                const baseUrl = input.baseUrl.trim();
                if (baseUrl !== '') {
                    let parsed;
                    try {
                        parsed = new URL(baseUrl);
                    }
                    catch {
                        throw new TricksterContraptionError('CONFIG_INVALID', '后端地址不合法: ' + baseUrl);
                    }
                    if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
                        throw new TricksterContraptionError('CONFIG_INVALID', '后端地址必须是 http 或 https');
                    }
                }
                await this.store.setConfig({ baseUrl, username: input.username.trim() });
                // The watcher captured the previous base URL at spawn time.
                this.restartWatcher();
                return await this.configView();
            }
            catch (error) {
                fail(error);
            }
        }
        /** Write the password into the credential seam. */
        async setSecret(input) {
            try {
                await this.credentials.savePassword(input.password);
                return await this.configView();
            }
            catch (error) {
                fail(error);
            }
        }
        /** Run the non-interactive CLI login. */
        async login() {
            try {
                const binary = this.binary;
                if (binary === undefined) {
                    throw new TricksterContraptionError('CLI_NOT_FOUND', 'Ayla CLI 未找到：无法登录');
                }
                const state = await this.store.read();
                if (state.config.baseUrl === '') {
                    throw new TricksterContraptionError('CONFIG_INVALID', '请先填写后端地址');
                }
                const secrets = await this.credentials.read();
                if (secrets.password === undefined) {
                    throw new TricksterContraptionError('CREDENTIAL_MISSING', '请先设置密码');
                }
                const result = await this.run(binary.command, [
                    ...binary.prefixArgs, 'login',
                    '--username', state.config.username,
                    '--password-stdin',
                    '--base-url', state.config.baseUrl,
                ], { input: secrets.password + '\n', timeoutMs: 60_000, env: this.childEnv() });
                if (result.code !== 0) {
                    const detail = parseCliError(result.stdout) ?? parseCliError(result.stderr) ?? result.stderr.trim() ?? '退出码 ' + String(result.code);
                    throw new TricksterContraptionError('LOGIN_FAILED', 'Ayla 登录失败：' + detail);
                }
                this.status = await probeCliStatus(binary, this.run, this.childEnv());
                await this.store.setHealth({
                    cliReady: true,
                    loggedIn: this.status.loggedIn,
                    connected: this.status.connected,
                    lastError: null,
                });
                this.lastError = undefined;
                this.restartWatcher();
                return await this.currentStatus();
            }
            catch (error) {
                fail(error);
            }
        }
        /** Read CLI, login, MCP, and connection status. */
        async getStatus() {
            try {
                return await this.currentStatus();
            }
            catch (error) {
                fail(error);
            }
        }
        /** Change the inbound mode. */
        async setMode(input) {
            try {
                const requested = input.mode;
                if (requested !== 'standalone' && requested !== 'managed') {
                    throw new TricksterContraptionError('CONFIG_INVALID', '未知模式: ' + String(requested));
                }
                if (requested === 'managed' && this.gate === undefined) {
                    throw new TricksterContraptionError('MODE_UNAVAILABLE', MANAGED_UNAVAILABLE);
                }
                await this.store.setMode(requested);
                this.mode = requested;
                if (requested === 'managed')
                    this.registerKinds();
                else
                    this.disposeKinds();
                return await this.state();
            }
            catch (error) {
                fail(error);
            }
        }
        /** Insert or replace one standalone session subscription. */
        async upsertSubscription(input) {
            try {
                const sessionId = input.sessionId.trim();
                if (sessionId === '')
                    throw new TricksterContraptionError('CONFIG_INVALID', '目标会话不能为空');
                const kinds = (input.kinds ?? []).filter(kind => kind === KIND_MESSAGE || kind === KIND_NOTICE);
                const trimmedId = input.id === undefined ? '' : input.id.trim();
                const id = trimmedId === '' ? 'sub-' + Date.now().toString(36) : trimmedId;
                await this.store.upsertSubscription({
                    id,
                    sessionId,
                    kinds,
                    enabled: input.enabled !== false,
                });
                return await this.state();
            }
            catch (error) {
                fail(error);
            }
        }
        /** Delete one standalone session subscription. */
        async deleteSubscription(id) {
            try {
                await this.store.deleteSubscription(id);
                return await this.state();
            }
            catch (error) {
                fail(error);
            }
        }
    };
})();
export { TricksterContraption };
//# sourceMappingURL=service.js.map