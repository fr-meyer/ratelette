/** Private operator-owned child pipes; no CLI, tool, HTTP or channel registration.
 * The asynchronous parent observation is never the final worker authority.
 */
import { ChildProcess } from "node:child_process";
import { randomBytes } from "node:crypto";

const schema = "ratelette.native_pilot_bridge/v1";
const maxFrameBytes = 8192;
const maxAuthorityChecks = 128;
const blocked = () => new Error("pilot-native-bridge-blocked-or-unresolved");
const encode = frame => JSON.stringify(Object.fromEntries(Object.entries(frame).sort())) + "\n";
const keysMatch = (frame, keys) => Object.keys(frame).sort().join(",") === keys.sort().join(",");

const awaitOwner = (promise, signal) => new Promise((resolve, reject) => {
  const aborted = () => reject(blocked());
  if (signal.aborted) return aborted();
  signal.addEventListener("abort", aborted, { once: true });
  Promise.resolve(promise).then(resolve, reject).finally(() => signal.removeEventListener("abort", aborted));
});

export function createRatelettePilotProcessDispatch({
  launchWorker, readNativeAuthority, enabled = false, signal,
  maxDurationMs = 600_000,
}) {
  if (typeof enabled !== "boolean" || typeof launchWorker !== "function" ||
      typeof readNativeAuthority !== "function" ||
      !Number.isSafeInteger(maxDurationMs) || maxDurationMs < 100 || maxDurationMs > 600_000 ||
      (signal != null && !(signal instanceof AbortSignal))) {
    throw new Error("pilot-native-bridge-configuration-blocked");
  }
  let busy = false;
  const usedWorkers = new WeakSet();
  return async payload => {
    if (!enabled) throw new Error("pilot-native-bridge-disabled");
    if (busy || signal?.aborted || !payload || !Object.isFrozen(payload)) throw blocked();
    busy = true;
    const controller = new AbortController();
    const attemptId = randomBytes(16).toString("hex");
    let worker;
    let closed;
    let killTimer;
    let stopping = false;
    const stopWorker = () => {
      // Failed spawn has no owned process. Never signal a zero/absent PID.
      if (stopping || !(worker instanceof ChildProcess) ||
          !Number.isSafeInteger(worker.pid) || worker.pid <= 0) return;
      stopping = true;
      worker.stdin?.destroy();
      worker.stdout?.resume();
      worker.stderr?.resume();
      worker.kill("SIGTERM");
      killTimer = setTimeout(() => worker.kill("SIGKILL"), 1000);
      killTimer.unref();
    };
    const abort = () => controller.abort();
    signal?.addEventListener("abort", abort, { once: true });
    controller.signal.addEventListener("abort", stopWorker, { once: true });
    const timer = setTimeout(abort, maxDurationMs);
    try {
      if (await awaitOwner(readNativeAuthority({ signal: controller.signal }), controller.signal) !== true ||
          controller.signal.aborted) {
        throw blocked();
      }
      // Only the fixed operator bootstrap selects a fresh dedicated child,
      // environment and runner inputs. No message fields reach this function.
      worker = launchWorker();
      if (worker instanceof ChildProcess) {
        worker.on("error", () => {});
        if (usedWorkers.has(worker) || worker.exitCode !== null || worker.signalCode !== null) {
          worker = undefined;
          throw blocked();
        }
        usedWorkers.add(worker);
        // Capture terminal close before validation, including spawn failure.
        // No PID-absence inference or leaked unhandled ChildProcess error.
        closed = new Promise(resolve => worker.once("close", resolve));
      }
      if (!(worker instanceof ChildProcess) || !worker.stdin || !worker.stdout ||
          !Number.isSafeInteger(worker.pid) || worker.pid <= 0 ||
          worker.exitCode !== null || worker.signalCode !== null || controller.signal.aborted) throw blocked();
      return await new Promise((resolve, reject) => {
        let buffer = "";
        let sequence = 0;
        let processing = false;
        let completed = false;
        let accepted = false;
        let failure = false;
        const stop = () => {
          if (failure) return;
          failure = true;
          controller.abort();
          stopWorker();
        };
        const write = frame => {
          if (failure || worker.stdin.destroyed) throw blocked();
          const line = encode(frame);
          if (Buffer.byteLength(line) > maxFrameBytes) throw blocked();
          worker.stdin.write(line);
        };
        const handle = async frame => {
          if (failure || completed || processing || frame.attempt_id !== attemptId ||
              frame.schema_version !== schema) throw blocked();
          if (frame.kind === "complete") {
            if (!keysMatch(frame, ["schema_version", "kind", "attempt_id", "outcome"]) ||
                !["manual-review-required", "blocked-or-unresolved"].includes(frame.outcome)) throw blocked();
            completed = true;
            accepted = frame.outcome === "manual-review-required";
            worker.stdin.end();
            return;
          }
          if (frame.kind !== "authority-request" ||
              !keysMatch(frame, ["schema_version", "kind", "attempt_id", "sequence"]) ||
              !Number.isSafeInteger(frame.sequence) || frame.sequence !== sequence + 1 ||
              frame.sequence > maxAuthorityChecks) throw blocked();
          sequence = frame.sequence;
          processing = true;
          let allowed = false;
          try {
            allowed = await awaitOwner(readNativeAuthority({ signal: controller.signal }), controller.signal) === true;
          } catch {
            // Owner loss/refusal travels to the runner guard, preserving its
            // durable stop/unknown outcome instead of exposing private errors.
          }
          if (!failure && !controller.signal.aborted) {
            write({ schema_version: schema, kind: "authority-response",
              attempt_id: attemptId, sequence, allowed });
          }
          processing = false;
        };
        worker.stdout.setEncoding("utf8");
        worker.stdout.on("data", chunk => {
          if (failure) return;
          buffer += chunk;
          if (Buffer.byteLength(buffer) > maxFrameBytes) return stop();
          let end;
          while ((end = buffer.indexOf("\n")) >= 0) {
            const line = buffer.slice(0, end + 1);
            buffer = buffer.slice(end + 1);
            try {
              const frame = JSON.parse(line);
              if (!frame || Array.isArray(frame) || typeof frame !== "object" || encode(frame) !== line) {
                throw blocked();
              }
              void handle(frame).catch(stop);
            } catch {
              stop();
            }
          }
        });
        worker.stdout.resume();
        worker.stderr?.resume(); // Never collect/log private worker errors.
        worker.once("error", stop);
        worker.stdin.on("error", stop);
        worker.stdout.once("error", stop);
        worker.once("close", (code, terminalSignal) => {
          worker.stdin.destroy();
          if (failure || controller.signal.aborted || !completed || !accepted || processing || buffer ||
              code !== 0 || terminalSignal) {
            reject(blocked());
          } else {
            resolve(Object.freeze({ manual_review_required: true }));
          }
        });
        // A launch/bootstrap await can invalidate the first observation. The
        // worker also requires its final live native-owner check after every
        // reply; a cached async True response supplies no write authority.
        void (async () => {
          if (await awaitOwner(readNativeAuthority({ signal: controller.signal }), controller.signal) !== true ||
              controller.signal.aborted) {
            throw blocked();
          }
          write({ schema_version: schema, kind: "invoke", attempt_id: attemptId, payload });
        })().catch(stop);
      });
    } catch {
      stopWorker();
      if (closed) await closed;
      throw blocked();
    } finally {
      clearTimeout(timer);
      clearTimeout(killTimer);
      signal?.removeEventListener("abort", abort);
      controller.signal.removeEventListener("abort", stopWorker);
      controller.abort();
      busy = false; // Cleared after owned-child close, never on a queued reply.
    }
  };
}
