/** Owned private child pump. No launch hook, model tool or channel listener. */
import { ChildProcess } from "node:child_process";
import { randomBytes } from "node:crypto";
import { createPilotNativeEffectSession } from "./openclaw-whatsapp-pilot-effects.mjs";
import { assertNativeOwner, blockedEffect, parseEffectJson, MAX_FRAME } from "./pilot-native-effect-protocol.mjs";

export const START_SCHEMA = "ratelette.native_pilot_starter/v1";
const used = new WeakSet();
const owners = new WeakMap();

// A timer cannot interrupt a synchronous owner check. Check the same
// monotonic cutoff across startup, worker setup and every effect boundary.
function effectDeadline(start, maxDurationMs, parentDeadline) {
  if (!Number.isSafeInteger(maxDurationMs) || maxDurationMs < 1 || maxDurationMs > 600000 ||
      (parentDeadline !== undefined && !Number.isFinite(parentDeadline))) throw blockedEffect();
  return Math.min(start + maxDurationMs, parentDeadline ?? Infinity);
}

function remainingMs(deadline) {
  const remaining = deadline - performance.now();
  if (remaining <= 0) throw blockedEffect();
  return Math.ceil(remaining);
}

/** Bound the initial owner wait too. A late callback cannot launch a child. */
export async function executePilotNativeStartup({ executeCurrentEffect, effect, maxDurationMs, parentDeadline }) {
  const deadline = effectDeadline(performance.now(), maxDurationMs, parentDeadline);
  if (typeof executeCurrentEffect !== "function" || typeof effect !== "function") throw blockedEffect();
  let live = true, entered = false, timer;
  const assertLive = () => {
    if (!live || performance.now() >= deadline) throw blockedEffect();
  };
  try {
    const launch = assertNative => {
      assertLive();
      if (entered || typeof assertNative !== "function") throw blockedEffect();
      entered = true;
      const guard = () => { assertLive(); assertNativeOwner(assertNative); assertLive(); };
      guard();
      effect(guard);
    };
    const work = Promise.resolve().then(() => {
      assertLive();
      return executeCurrentEffect(launch);
    });
    const timeout = new Promise((_, reject) => {
      timer = setTimeout(() => { live = false; reject(blockedEffect()); }, remainingMs(deadline));
    });
    await Promise.race([work, timeout]);
    if (!entered) throw blockedEffect();
    assertLive();
  } catch { throw blockedEffect(); }
  finally { live = false; clearTimeout(timer); }
}

export function capturePilotNativeEffectWorker(worker) {
  if (owners.has(worker)) return;
  if (!(worker instanceof ChildProcess) || typeof worker.spawnfile !== "string" ||
      !Array.isArray(worker.spawnargs)) throw blockedEffect();
  // Capture is a fresh-spawn obligation, before any owner await. An actual
  // child whose streams/exit are already terminal cannot supply a future close
  // event. Refuse without taking ownership or touching a possibly reused PID.
  worker.on("error", () => {});
  if (!worker.stdin || !worker.stdout || worker.stdin.closed || worker.stdout.closed ||
      (Number.isSafeInteger(worker.pid) && worker.pid > 0 &&
        (worker.exitCode !== null || worker.signalCode !== null))) throw blockedEffect();
  const owner = { closed: false, exited: false, failed: false };
  worker.on("error", () => { owner.failed = true; });
  worker.once("exit", () => { owner.exited = true; });
  owner.terminal = new Promise(resolve => worker.once("close", (code, signal) => {
    owner.closed = true; owner.code = code; owner.signal = signal; resolve();
  }));
  owners.set(worker, owner);
}

function requestStop(worker, owner) {
  const running = () => !owner.closed && !owner.exited && worker.exitCode === null &&
    worker.signalCode === null && Number.isSafeInteger(worker.pid) && worker.pid > 0;
  worker.stdin?.destroy();
  if (!running() || owner.stopping) return;
  owner.stopping = true;
  worker.kill("SIGTERM");
  const force = setTimeout(() => { if (running()) worker.kill("SIGKILL"); }, 1000);
  void owner.terminal.then(() => clearTimeout(force));
}

export async function terminatePilotNativeEffectWorker(worker) {
  const owner = owners.get(worker);
  if (!owner || owner.closed) return;
  requestStop(worker, owner);
  await owner.terminal;
}

export async function runPilotNativeEffectWorker({ worker, roots, packetBytes, bodyBytes,
  credential, payload, executeCurrentEffect, maxDurationMs = 60000, parentDeadline, signal }) {
  const started = performance.now();
  let terminal, terminalClosed = false, childLive = false, failed = false, completed = false;
  let accepted = false, processing = false, buffer = Buffer.alloc(0), session, timer;
  const pending = new Set(), controller = new AbortController();
  const attemptId = randomBytes(16).toString("hex");
  const ownedWorker = worker instanceof ChildProcess && owners.has(worker) && !used.has(worker) &&
    typeof worker.spawnfile === "string" && Array.isArray(worker.spawnargs);
  let owner;
  const stop = () => {
    if (failed) return;
    failed = true; childLive = false; session?.close(); controller.abort();
    if (ownedWorker) requestStop(worker, owner);
  };
  const abort = () => stop();
  try {
    if (ownedWorker) {
      owner = owners.get(worker);
      used.add(worker);
      worker.on("error", stop);
      worker.once("exit", () => { childLive = false; session?.close(); controller.abort(); });
      terminal = owner.terminal.then(() => {
        terminalClosed = true; childLive = false;
        if (owner.code !== 0 || owner.signal || !completed) stop();
      });
    }
    if (!ownedWorker || !worker.stdin || !worker.stdout || !Number.isSafeInteger(worker.pid) ||
        worker.pid <= 0 || worker.exitCode !== null || worker.signalCode !== null ||
        typeof executeCurrentEffect !== "function" || signal?.aborted || owner.closed || owner.exited || owner.failed) throw blockedEffect();
    const deadline = effectDeadline(started, maxDurationMs, parentDeadline);
    childLive = true;
    signal?.addEventListener("abort", abort, { once: true });
    timer = setTimeout(stop, remainingMs(deadline));
    const assertChild = () => {
      if (performance.now() >= deadline || failed || completed || !childLive || terminalClosed || controller.signal.aborted ||
          owner.closed || owner.exited || owner.failed || worker.exitCode !== null || worker.signalCode !== null) throw blockedEffect();
    };
    const currentEffect = effect => {
      assertChild();
      const work = Promise.resolve(executeCurrentEffect(assertNative => {
        assertChild();
        effect(() => { assertChild(); assertNativeOwner(assertNative); assertChild(); });
      }));
      // Abort ends this wait; any later native callback must still fail its
      // scoped child assertion before touching a descriptor or HTTP request.
      return new Promise((resolve, reject) => {
        const cancel = () => reject(blockedEffect());
        controller.signal.addEventListener("abort", cancel, { once: true });
        if (controller.signal.aborted) cancel();
        work.then(resolve, reject).finally(() => controller.signal.removeEventListener("abort", cancel));
      });
    };
    session = createPilotNativeEffectSession({ roots, packetBytes, bodyBytes,
      credential, messageId: payload.message_id, attemptId,
      executeCurrentEffect: currentEffect, signal: controller.signal });
    const send = frame => {
      if (failed || worker.stdin.destroyed) throw blockedEffect();
      const line = JSON.stringify(frame) + "\n";
      if (Buffer.byteLength(line) > MAX_FRAME) throw blockedEffect();
      assertChild();
      worker.stdin.write(line);
    };
    const handle = async bytes => {
      const frame = parseEffectJson(bytes);
      if (performance.now() >= deadline || failed || completed || processing) throw blockedEffect();
      if (frame.kind === "complete") {
        if (Object.keys(frame).sort().join() !== ["schema_version", "kind", "attempt_id", "outcome"].sort().join() ||
            frame.schema_version !== START_SCHEMA || frame.attempt_id !== attemptId ||
            !["manual-review-required", "blocked-or-unresolved"].includes(frame.outcome)) throw blockedEffect();
        completed = true; accepted = frame.outcome === "manual-review-required";
        session.close(); worker.stdin.end(); return;
      }
      processing = true;
      try { send(await session.accept(bytes)); }
      finally { processing = false; }
    };
    worker.stdout.on("data", chunk => {
      if (failed) return;
      try {
        if (processing || completed || buffer.length + chunk.length > MAX_FRAME) throw blockedEffect();
        buffer = Buffer.concat([buffer, chunk]);
        const newline = buffer.indexOf(10);
        if (newline >= 0) {
          const bytes = buffer.subarray(0, newline);
          buffer = buffer.subarray(newline + 1);
          // Fixed child performs one request/reply at a time, never pipelines.
          if (buffer.length) throw blockedEffect();
          const work = handle(bytes).catch(stop);
          pending.add(work); void work.finally(() => pending.delete(work));
        }
      } catch { stop(); }
    });
    worker.stdout.on("error", stop);
    worker.stdin.on("error", stop);
    worker.stderr?.resume(); // Drain without retaining private errors.
    send({ schema_version: START_SCHEMA, kind: "invoke", attempt_id: attemptId, payload });
    await terminal;
    await Promise.allSettled([...pending]);
    if (performance.now() >= deadline || failed || !completed || !accepted || buffer.length) throw blockedEffect();
    return Object.freeze({ outcome: "manual-review-required", runtime_enabled: false });
  } catch { stop(); throw blockedEffect(); }
  finally {
    if (ownedWorker && !terminalClosed) {
      stop();
      await terminal;
    }
    await Promise.allSettled([...pending]);
    session?.close(); clearTimeout(timer);
    signal?.removeEventListener("abort", abort);
  }
}
