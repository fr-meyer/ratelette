import { realpathSync } from "node:fs";
import { selectNativeTestPython, TEST_PYTHON_VARIABLE } from "./fixtures/native_test_python.mjs";
const testPython = selectNativeTestPython(process.env[TEST_PYTHON_VARIABLE]);
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { mkdtempSync, mkdirSync, readFileSync, writeFileSync, existsSync, readdirSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { once } from "node:events";
import { test } from "node:test";
import { createRatelettePilotProcessDispatch } from "../scripts/openclaw-whatsapp-pilot-bridge.mjs";
import { createRatelettePilotClaim } from "../scripts/openclaw-whatsapp-pilot-adapter.mjs";

const repo = resolve(import.meta.dirname, "..");
const route = { account_id: "example-account", agent_id: "example-agent", sender_e164: "+12025550113", receiver_e164: "+12025550111" };
const resolved = { accountId: "example-account", agentId: "example-agent" };

function nativeMessage(payload) {
  return { admission: { accountId: "example-account", account: { enabled: true }, isSelfChat: false,
      conversation: { kind: "direct", id: route.sender_e164 }, sender: { id: route.sender_e164 },
      ingress: { admission: "dispatch", decision: "allow" }, senderAccess: { allowed: true } },
    event: { id: payload.message_id, timestamp: payload.sent_at_ms,
      approval: { schemaVersion: "whatsapp.inbound-approval/v1", messageId: payload.message_id,
        sentAt: payload.sent_at_ms, receivedAt: payload.received_at_ms, fromMe: false,
        forwarded: false, plainText: true, singleton: true, text: payload.text } },
    payload: { body: payload.text },
    platform: { senderE164: route.sender_e164, selfE164: route.receiver_e164, fromMe: false } };
}

async function withWorker(mode, action) {
  const directory = mkdtempSync(join(realpathSync(tmpdir()), "ratelette-bridge-"));
  const temp = join(directory, "private-temp");
  mkdirSync(temp, { mode: 0o700 });
  writeFileSync(join(directory, "fixture-owner.json"), JSON.stringify({ allowed: true }), { mode: 0o600 });
  const worker = spawn(testPython, ["-W", "error::RuntimeWarning", "tests/fixtures/native_bridge_worker.py", directory, mode], {
    cwd: repo, stdio: ["pipe", "pipe", "pipe"],
    env: { PATH: "/usr/bin:/bin", TMPDIR: temp, PYTHONDONTWRITEBYTECODE: "1", PYTHONPATH: "src:tests" },
  });
  let closed = false;
  const close = once(worker, "close").then(() => { closed = true; });
  worker.stderr.resume();
  try {
    const ready = await new Promise((resolveReady, rejectReady) => {
      let text = "";
      const data = chunk => {
        text += chunk;
        const end = text.indexOf("\n");
        if (end < 0) return;
        worker.stdout.off("data", data);
        worker.stdout.pause();
        resolveReady(JSON.parse(text.slice(0, end)));
      };
      worker.stdout.setEncoding("utf8");
      worker.stdout.on("data", data);
      worker.once("error", rejectReady);
      worker.once("exit", () => rejectReady(new Error("synthetic bootstrap exited")));
    });
    const payload = Object.freeze(ready.payload);
    const result = () => JSON.parse(readFileSync(join(directory, "fixture-result.json"), "utf8"));
    await action({ worker, payload, directory, ready, result });
  } finally {
    if (!closed && Number.isSafeInteger(worker.pid) && worker.pid > 0) worker.kill("SIGTERM");
    await close;
    rmSync(directory, { recursive: true });
  }
}

test("disabled bridge and denied owner never call the worker launcher", async () => {
  let launches = 0;
  let observations = 0;
  const config = { launchWorker: () => { launches++; }, readNativeAuthority: async () => { observations++; return false; } };
  await assert.rejects(createRatelettePilotProcessDispatch(config)(Object.freeze({})), /bridge-disabled/);
  assert.equal(observations, 0);
  await assert.rejects(createRatelettePilotProcessDispatch({ ...config, enabled: true })(Object.freeze({})), /blocked-or-unresolved/);
  assert.equal(launches, 0);
});

test("a concurrent claim cannot launch while an owner check is pending", async () => {
  const controller = new AbortController();
  let started;
  const ready = new Promise(resolveReady => { started = resolveReady; });
  let launches = 0;
  const dispatch = createRatelettePilotProcessDispatch({ enabled: true, signal: controller.signal,
    launchWorker: () => { launches++; }, readNativeAuthority: () => { started(); return new Promise(() => {}); } });
  const first = dispatch(Object.freeze({}));
  await ready;
  await assert.rejects(dispatch(Object.freeze({})), /blocked-or-unresolved/);
  controller.abort();
  await assert.rejects(first, /blocked-or-unresolved/);
  assert.equal(launches, 0);
});

test("the session deadline covers the initial owner await without real waiting", async context => {
  context.mock.timers.enable({ apis: ["setTimeout"] });
  let started;
  const ready = new Promise(resolveReady => { started = resolveReady; });
  let launches = 0;
  const dispatch = createRatelettePilotProcessDispatch({ enabled: true, maxDurationMs: 100,
    launchWorker: () => { launches++; }, readNativeAuthority: () => { started(); return new Promise(() => {}); } });
  const pending = dispatch(Object.freeze({}));
  await ready;
  context.mock.timers.tick(100);
  await assert.rejects(pending, /blocked-or-unresolved/);
  assert.equal(launches, 0);
});

test("actual native claim, private child and guarded fake runner dispatch once and stay manual", async () => {
  await withWorker("valid", async ({ worker, payload, result }) => {
    const dispatch = createRatelettePilotProcessDispatch({ enabled: true, launchWorker: () => worker,
      readNativeAuthority: async () => true });
    const claim = createRatelettePilotClaim({ route, enabled: true, dispatch });
    const outcome = await claim({ message: nativeMessage(payload), route: resolved });
    assert.equal(outcome.code, "pilot-attempt-recorded-manual-review");
    assert.equal(worker.exitCode, 0);
    assert.equal(result().fake_posts, 1);
    assert.equal(result().consumed, 1);
    assert.equal(result().phase, "accepted-unverified");
    assert.ok(result().current_owner_checks > 1);
    await assert.rejects(dispatch(payload), /blocked-or-unresolved/);
    assert.equal(result().fake_posts, 1);
  });
});

test("queued stale True at HTTP construction is refused by the final worker owner", async () => {
  await withWorker("http-construction", async ({ worker, payload, directory, result }) => {
    const dispatch = createRatelettePilotProcessDispatch({ enabled: true, launchWorker: () => worker,
      readNativeAuthority: async () => {
        if (existsSync(join(directory, "http-constructed"))) {
          writeFileSync(join(directory, "fixture-owner.json"), JSON.stringify({ allowed: false }));
        }
        // Deliberately stale observation: final authority must be read after
        // this async parent reply crosses the pipe, not inferred from True.
        return true;
      } });
    assert.equal((await dispatch(payload)).manual_review_required, true);
    assert.equal(result().fake_posts, 0);
    assert.equal(result().consumed, 1);
    assert.equal(result().phase, "unknown");
  });
});

test("owner read failure reaches the worker as a refusal without exposing details", async () => {
  await withWorker("valid", async ({ worker, payload, result }) => {
    let observations = 0;
    const dispatch = createRatelettePilotProcessDispatch({ enabled: true, launchWorker: () => worker,
      readNativeAuthority: async () => {
        if (++observations >= 3) throw new Error("PRIVATE_FIXTURE_DETAIL");
        return true;
      } });
    await assert.rejects(dispatch(payload), error => error.message === "pilot-native-bridge-blocked-or-unresolved");
    assert.equal(result().fake_posts, 0);
    assert.equal(result().consumed, 0);
    assert.equal(worker.exitCode, 0);
  });
});

test("a missing final current-owner interface cannot consume or reserve", async () => {
  await withWorker("missing-owner", async ({ worker, payload, result }) => {
    const dispatch = createRatelettePilotProcessDispatch({ enabled: true, launchWorker: () => worker,
      readNativeAuthority: async () => true });
    await assert.rejects(dispatch(payload), /blocked-or-unresolved/);
    assert.equal(result().fake_posts, 0);
    assert.equal(result().consumed, 0);
    assert.equal(result().reserved, false);
  });
});

test("revocation after durable consumption blocks reads despite stale parent replies", async () => {
  await withWorker("after-consume", async ({ worker, payload, result }) => {
    const dispatch = createRatelettePilotProcessDispatch({ enabled: true, launchWorker: () => worker,
      readNativeAuthority: async () => true });
    await assert.rejects(dispatch(payload), /blocked-or-unresolved/);
    assert.equal(result().consumed, 1);
    assert.equal(result().runtime_reads, 0);
    assert.equal(result().reserved, false);
    assert.equal(result().fake_posts, 0);
  });
});

test("abort during an owner await closes the dedicated child before releasing the caller", async () => {
  await withWorker("valid", async ({ worker, payload, ready }) => {
    const controller = new AbortController();
    let observations = 0;
    const dispatch = createRatelettePilotProcessDispatch({ enabled: true, signal: controller.signal,
      launchWorker: () => worker, readNativeAuthority: async () => {
        if (++observations >= 3) {
          controller.abort();
          return new Promise(() => {});
        }
        return true;
      } });
    await assert.rejects(dispatch(payload), /blocked-or-unresolved/);
    assert.ok(worker.signalCode || worker.exitCode !== null);
    assert.equal(readdirSync(ready.approvals_root).filter(name => name.startsWith("approval_")).length, 0);
  });
});

test("spawn failure is terminal and has no unhandled child error", async () => {
  const signals = [];
  const dispatch = createRatelettePilotProcessDispatch({ enabled: true,
    launchWorker: () => {
      const worker = spawn("/nonexistent/ratelette-synthetic-worker", [], { stdio: ["pipe", "pipe", "pipe"] });
      // Keep the regression safe on the original bug: never signal a group
      // through a failed-spawn handle, even if the production guard regresses.
      worker.kill = signal => { signals.push(signal); return false; };
      return worker;
    },
    readNativeAuthority: async () => true });
  await assert.rejects(dispatch(Object.freeze({})), /blocked-or-unresolved/);
  assert.deepEqual(signals, []);
});
