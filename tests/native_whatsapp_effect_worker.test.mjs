import { realpathSync } from "node:fs";
import { tmpdir } from "node:os";
import { selectNativeTestPython, TEST_PYTHON_VARIABLE } from "./fixtures/native_test_python.mjs";
const testPython = selectNativeTestPython(process.env[TEST_PYTHON_VARIABLE]);
/** Test-only real child + private pump, synthetic capability/FS/provider.
 * Neither the production starter nor the production operator binder executes.
 */
import { spawn } from "node:child_process";
import { once } from "node:events";
import { mkdtempSync, mkdirSync, openSync, closeSync, writeFileSync, readFileSync,
  rmSync, constants as C, fsyncSync, statSync, readdirSync } from "node:fs";
import { join, resolve } from "node:path";
import { mock, test } from "node:test";
import assert from "node:assert/strict";

const paths = new WeakMap();
let openingApproval = false;
let fakePosts = 0, live = true, revokeBefore, partial, delayedHttpClose = false, httpSettled = false;
mock.module("../scripts/pilot-native-effect-io.mjs", { namedExports: {
  readPilotRecord: (roots, role, name) => readFileSync(join(paths.get(roots), role, name)),
  writePilotRecord: (roots, role, name, bytes, guard) => {
    if (revokeBefore && name.startsWith(revokeBefore)) live = false;
    openingApproval = name.startsWith("approval_");
    try { guard(); } finally { openingApproval = false; }
    const fd = openSync(join(paths.get(roots), role, name), C.O_CREAT | C.O_EXCL | C.O_WRONLY | C.O_NOFOLLOW, 0o600);
    try {
      if (partial && name.startsWith(partial)) { writeFileSync(fd, bytes.subarray(0, 10)); throw Error("fixture-partial"); }
      guard(); writeFileSync(fd, bytes); guard(); fsyncSync(fd);
    } finally { closeSync(fd); }
  },
  submitPilotPost: ({ path, credential, bytes, assertCurrent, signal }) => {
    if (revokeBefore === "post") live = false;
    assertCurrent(); assert.equal(path, "/listings/demo/overrides");
    assert.equal(credential, "FAKE-NATIVE-KEY"); assert.ok(Buffer.isBuffer(bytes));
    fakePosts++;
    if (delayedHttpClose) return new Promise((_, reject) => signal.addEventListener("abort", () => {
      setTimeout(() => { httpSettled = true; reject(Error("fixture-request-closed")); }, 40);
    }, { once: true }));
    return Promise.resolve(200);
  },
} });
const { runPilotNativeEffectWorker, capturePilotNativeEffectWorker,
  terminatePilotNativeEffectWorker, executePilotNativeStartup } = await import("../scripts/openclaw-whatsapp-pilot-effect-worker.mjs");
const { createRatelettePilotEffectClaim } = await import("../scripts/openclaw-whatsapp-pilot-adapter.mjs");
const realIO = await import("../scripts/pilot-native-effect-io.mjs?pump-root-proof");
const tmp = realpathSync(tmpdir()), workerFile = resolve("tests/fixtures/native_effect_protocol_worker.py");

const firstLine = child => new Promise((resolveLine, reject) => {
  let buffer = Buffer.alloc(0);
  const data = chunk => {
    buffer = Buffer.concat([buffer, chunk]);
    if (buffer.length > 8192) return reject(Error("fixture-ready-size"));
    const end = buffer.indexOf(10);
    if (end >= 0) { child.stdout.off("data", data); resolveLine(JSON.parse(buffer.subarray(0, end))); }
  };
  child.stdout.on("data", data); child.once("error", reject);
  child.stdout.once("end", () => reject(new Error("child closed before fixture-ready")));
});
const nativeInput = payload => ({ message: {
  admission: { accountId: payload.account_id, account: { enabled: true }, isSelfChat: false,
    conversation: { kind: "direct", id: payload.sender_e164 }, sender: { id: payload.sender_e164 },
    ingress: { admission: "dispatch", decision: "allow" }, senderAccess: { allowed: true } },
  event: { id: payload.message_id, timestamp: payload.sent_at_ms, approval: {
    schemaVersion: "whatsapp.inbound-approval/v1", messageId: payload.message_id,
    sentAt: payload.sent_at_ms, receivedAt: payload.received_at_ms, fromMe: false,
    forwarded: false, plainText: true, singleton: true, text: payload.text } },
  payload: { body: payload.text }, platform: { senderE164: payload.sender_e164, selfE164: payload.receiver_e164, fromMe: false } },
  route: { accountId: payload.account_id, agentId: payload.agent_id } });

async function run({ mode = "normal", revoke = null, partialRecord = null, missingCapability = false,
  delayedOwner = false, ownerError = false, externalAbort = false, replay = false,
  ownerAfterPost = false, assertion = null, parentDeadline, onClose } = {}) {
  const root = mkdtempSync(join(tmp, "native-pump-")), rootPaths = {};
  for (const role of ["approvals", "journal", "archive"]) {
    rootPaths[role] = join(root, role); mkdirSync(rootPaths[role], { mode: 0o700 });
    writeFileSync(join(rootPaths[role], ".lock"), "", { mode: 0o600 });
  }
  const roots = realIO.openPilotRootDescriptors(rootPaths); paths.set(roots, root);
  const descriptors = realIO.pilotInheritedDescriptors(roots);
  const child = spawn(testPython, ["-B", workerFile, root, mode], {
    env: { PATH: "/usr/bin:/bin", TMPDIR: tmp,
      PYTHONPATH: resolve("src")+":"+resolve("tests"), PYTHONDONTWRITEBYTECODE: "1" },
    stdio: ["pipe", "pipe", "pipe", ...descriptors.flatMap(x => [x.directory, x.lock])],
  });
  capturePilotNativeEffectWorker(child);
  if (onClose) child.once("close", onClose);
  const deadline = setTimeout(() => child.kill("SIGKILL"), 90000);
  const clock = Date.now;
  let lateCallback, lateCalls = 0, result;
  try {
    const facts = await firstLine(child); Date.now = () => facts.now_ms;
    fakePosts = 0; live = true; revokeBefore = revoke; partial = partialRecord;
    delayedHttpClose = ownerAfterPost; httpSettled = false;
    const controller = new AbortController();
    const executeCurrentEffect = async effect => {
      await Promise.resolve();
      if (ownerError) throw Error("fixture-owner-unavailable");
      if (delayedOwner) { lateCallback = effect; await new Promise(() => {}); }
      let scoped = true;
      const guard = () => { if (!scoped || !live) throw Error("fixture-owner-revoked"); };
      try { guard(); effect(assertion ?? guard); if (ownerAfterPost && fakePosts) throw Error("fixture-postcondition-owner-revoked"); }
      finally { scoped = false; }
    };
    const args = { worker: child, roots, packetBytes: Buffer.from(facts.packet, "base64"),
      bodyBytes: Buffer.from(facts.body, "base64"), credential: "FAKE-NATIVE-KEY", payload: facts.payload,
      executeCurrentEffect, maxDurationMs: mode === "ignore-term" || delayedOwner ? 60 : 8000,
      signal: controller.signal, parentDeadline };
    const route = Object.fromEntries(["account_id", "agent_id", "sender_e164", "receiver_e164"].map(key => [key, facts.payload[key]]));
    const claim = createRatelettePilotEffectClaim({ route, enabled: true, dispatch: async (payload, capability) => {
      assert.equal(capability.executeCurrentEffect, executeCurrentEffect);
      const work = runPilotNativeEffectWorker({ ...args, payload, ...capability });
      if (externalAbort) setTimeout(() => controller.abort(), 30);
      return work;
    } });
    const input = nativeInput(facts.payload);
    if (!missingCapability) input.executeCurrentEffect = executeCurrentEffect;
    const started = performance.now();
    result = await claim(input);
    const elapsed = performance.now()-started;
    if (lateCallback) assert.throws(() => { lateCallback(() => { lateCalls++; }); });
    if (replay) await assert.rejects(runPilotNativeEffectWorker(args));
    if (!missingCapability) assert.notEqual(child.exitCode === null && child.signalCode === null, true, "pump must join child terminal");
    return { result, fakePosts, elapsed, lateCalls, httpSettled, files: Object.fromEntries(Object.entries(rootPaths).map(([role, path]) =>
      [role, readdirSync(path).filter(name => name !== ".lock").map(name => ({ name, size: statSync(join(path, name)).size }))])) };
  } finally {
    clearTimeout(deadline); Date.now = clock;
    await terminatePilotNativeEffectWorker(child);
    realIO.closePilotRootDescriptors(roots); rmSync(root, { recursive: true });
  }
}

test("actual private pump joins real fixed fixture handler and native adapter, exactly one fake POST", async () => {
  const result = await run({ replay: true });
  assert.equal(result.result.code, "pilot-attempt-recorded-manual-review"); assert.equal(result.fakePosts, 1);
  assert.equal(result.files.approvals.length, 3); assert.equal(result.files.journal.length, 4);
  assert.equal(result.files.archive.length, 2);
});
for (const [kind, assertion] of [
  ["false", () => false], ["async", async () => {}],
]) {
  test(`private pump refuses a ${kind} owner assertion before consumption`, async () => {
    const result = await run({ assertion });
    assert.equal(result.result.code, "pilot-attempt-blocked-or-unresolved");
    assert.equal(result.fakePosts, 0);
    assert.ok(Object.values(result.files).every(files => !files.length));
  });
}
test("an owner check that reaches the worker deadline cannot create an approval", async t => {
  // Advance monotonic time inside the last synchronous check before open.
  // The event loop cannot run the timeout and the packet clock stays valid.
  let now = 0;
  t.mock.method(performance, "now", () => now);
  const result = await run({ assertion: () => { if (openingApproval) now = 8000; } });
  assert.equal(now, 8000);
  assert.equal(result.files.approvals.length, 0);
  assert.equal(result.result.code, "pilot-attempt-blocked-or-unresolved");
  assert.equal(result.fakePosts, 0);
  assert.ok(Object.values(result.files).every(files => !files.length));
});
test("startup refuses an expired parent deadline before asking the owner", async t => {
  t.mock.method(performance, "now", () => 100);
  let asked = false;
  await assert.rejects(executePilotNativeStartup({ maxDurationMs: 8000, parentDeadline: 100,
    executeCurrentEffect: effect => { asked = true; effect(() => {}); }, effect: () => {} }));
  assert.equal(asked, false);
});
test("child closure past the starter deadline cannot report success or repeat the POST", async t => {
  let now = 0;
  t.mock.method(performance, "now", () => now);
  const result = await run({ parentDeadline: 4000, onClose: () => { now = 4001; } });
  assert.equal(now, 4001);
  assert.equal(result.result.code, "pilot-attempt-blocked-or-unresolved");
  assert.equal(result.fakePosts, 1);
  assert.equal(result.files.approvals.length, 3);
  assert.equal(result.files.journal.length, 4);
});
test("DTO fields cannot replace a missing live native capability", async () => {
  const result = await run({ missingCapability: true });
  assert.equal(result.result.code, "pilot-attempt-blocked-or-unresolved"); assert.equal(result.fakePosts, 0);
  assert.equal(result.files.approvals.length, 0);
});
for (const revoke of ["approval_", "execution_", "dispatch_", "post", "receipt_"]) {
  test(`fresh owner revocation at ${revoke} refuses further privileged effects`, async () => {
    const result = await run({ revoke });
    assert.equal(result.result.code, "pilot-attempt-blocked-or-unresolved");
    assert.equal(result.fakePosts, revoke === "receipt_" ? 1 : 0);
    if (revoke === "approval_") assert.equal(result.files.approvals.length, 0);
    if (revoke === "post" || revoke === "receipt_") assert.equal(result.files.journal.filter(x => x.name.startsWith("dispatch_")).length, 1);
    assert.equal(result.files.archive.length, 0);
  });
}
for (const mode of ["duplicate", "oversize", "pipelined", "eof"]) {
  test(`private child ${mode} is joined and refused without a POST`, async () => {
    const result = await run({ mode });
    assert.equal(result.result.code, "pilot-attempt-blocked-or-unresolved"); assert.equal(result.fakePosts, 0);
  });
}
for (const options of [{ mode: "ignore-term" }, { delayedOwner: true }, { mode: "exit-before-owner", delayedOwner: true },
  { delayedOwner: true, externalAbort: true }, { ownerError: true }]) {
  test(`owned child cancellation/refusal ${JSON.stringify(options)} settles without late effects`, async () => {
    const result = await run(options); assert.equal(result.result.code, "pilot-attempt-blocked-or-unresolved");
    assert.equal(result.fakePosts, 0); assert.equal(result.lateCalls, 0); assert.ok(result.elapsed < 2500);
  });
}
test("partial immutable record survives pump refusal, no fake POST", async () => {
  const result = await run({ partialRecord: "approval_" });
  assert.equal(result.fakePosts, 0); assert.equal(result.files.approvals.length, 1);
  assert.equal(result.files.approvals[0].size, 10);
});
test("owner rejection after HTTP initiation cancels and joins request settlement before child/root close", async () => {
  const result = await run({ ownerAfterPost: true });
  assert.equal(result.result.code, "pilot-attempt-blocked-or-unresolved");
  assert.equal(result.fakePosts, 1); assert.equal(result.httpSettled, true);
  assert.equal(result.files.journal.filter(x => x.name.startsWith("dispatch_")).length, 1);
  assert.equal(result.files.journal.filter(x => x.name.startsWith("receipt_")).length, 0);
});
test("failed actual child spawn is captured before owner wait and terminally joined", async () => {
  const child = spawn("/nonexistent-ratelette-test-interpreter", [], { stdio: ["pipe", "pipe", "pipe"] });
  capturePilotNativeEffectWorker(child);
  await new Promise(resolveWait => setTimeout(resolveWait, 30));
  await assert.rejects(runPilotNativeEffectWorker({ worker: child, executeCurrentEffect: async () => {} }));
  await terminatePilotNativeEffectWorker(child);
});
test("uncaptured completed child refuses promptly without adopting or killing its PID", async () => {
  const child = spawn(process.execPath, ["-e", ""], { stdio: ["pipe", "pipe", "pipe"] });
  child.stdout.resume(); child.stderr.resume(); await once(child, "close");
  let kills = 0; child.kill = () => { kills++; throw Error("stale child must not be killed"); };
  const work = runPilotNativeEffectWorker({ worker: child, executeCurrentEffect: async () => {}, maxDurationMs: 20 });
  let timeout;
  try {
    const outcome = await Promise.race([work.then(() => "resolved", () => "refused"),
      new Promise(resolveWait => { timeout = setTimeout(() => resolveWait("hung"), 200); })]);
    assert.equal(outcome, "refused"); assert.equal(kills, 0);
    assert.throws(() => capturePilotNativeEffectWorker(child));
  } finally { clearTimeout(timeout); }
});
test("uncaptured living child is not owned, terminated or awaited by pump refusal", async () => {
  const child = spawn(process.execPath, ["-e", "setInterval(()=>{},1000)"], { stdio: ["pipe", "pipe", "pipe"] });
  const terminal = once(child, "close"), realKill = child.kill.bind(child);
  let kills = 0; child.kill = () => { kills++; throw Error("unowned child must not be killed"); };
  try {
    await assert.rejects(runPilotNativeEffectWorker({ worker: child, executeCurrentEffect: async () => {}, maxDurationMs: 20 }));
    assert.equal(kills, 0); assert.equal(child.exitCode, null); assert.equal(child.signalCode, null);
  } finally { realKill("SIGTERM"); await terminal; }
});
test("startup refuses non-void or asynchronous assertions before invoking the effect", async () => {
  let launches = 0;
  for (const assertion of [() => false, () => true, () => 0, () => null, () => ({}),
    async () => {}, () => Promise.resolve(false), async () => { throw Error("revoked"); }]) {
    await assert.rejects(executePilotNativeStartup({ maxDurationMs: 1000,
      executeCurrentEffect: async effect => { effect(assertion); },
      effect: () => { launches++; } }));
  }
  assert.equal(launches, 0);
});
test("startup wait and its late callback cannot launch after the bounded lifetime", async () => {
  let later, launched = 0;
  await assert.rejects(executePilotNativeStartup({ maxDurationMs: 20,
    executeCurrentEffect: effect => { later = effect; return new Promise(() => {}); },
    effect: guard => { guard(); launched++; } }));
  assert.throws(() => later(() => {})); assert.equal(launched, 0);
});
test("startup capability scope ends on successful settlement and rejects later guards", async () => {
  let saved, launched = 0;
  await executePilotNativeStartup({ maxDurationMs: 200, executeCurrentEffect: async effect => {
    await Promise.resolve(); effect(() => {});
  }, effect: guard => { guard(); saved = guard; launched++; } });
  assert.equal(launched, 1); assert.throws(saved);
});
test("two real private children contend on existing root locks; restart cannot replay consumed message", async () => {
  const root = mkdtempSync(join(tmp, "native-pump-shared-")), rootPaths = {}, children = [], descriptions = [];
  for (const role of ["approvals", "journal", "archive"]) {
    rootPaths[role] = join(root, role); mkdirSync(rootPaths[role], { mode: 0o700 });
    writeFileSync(join(rootPaths[role], ".lock"), "", { mode: 0o600 });
  }
  const clock = Date.now;
  const create = async () => {
    const roots = realIO.openPilotRootDescriptors(rootPaths); descriptions.push(roots); paths.set(roots, root);
    const descriptors = realIO.pilotInheritedDescriptors(roots);
    const child = spawn(testPython, ["-B", workerFile, root, "normal"], {
      env: { PATH: "/usr/bin:/bin", TMPDIR: tmp, PYTHONDONTWRITEBYTECODE: "1",
        PYTHONPATH: resolve("src")+":"+resolve("tests") },
      stdio: ["pipe", "pipe", "pipe", ...descriptors.flatMap(x => [x.directory, x.lock])],
    });
    children.push(child); capturePilotNativeEffectWorker(child);
    const facts = await firstLine(child);
    return { child, roots, facts };
  };
  const pump = (value, executeCurrentEffect) => runPilotNativeEffectWorker({ worker: value.child, roots: value.roots,
    packetBytes: Buffer.from(value.facts.packet, "base64"), bodyBytes: Buffer.from(value.facts.body, "base64"),
    credential: "FAKE-NATIVE-KEY", payload: value.facts.payload, executeCurrentEffect, maxDurationMs: 8000 });
  const timeout = setTimeout(() => children.forEach(child => child.kill("SIGKILL")), 90000);
  let release;
  try {
    live = true; fakePosts = 0; partial = revokeBefore = null; delayedHttpClose = false;
    const first = await create(), second = await create(); Date.now = () => first.facts.now_ms;
    let entered;
    const waiting = new Promise(resolveWait => { entered = resolveWait; });
    const hold = new Promise(resolveWait => { release = resolveWait; });
    let firstEffect = true;
    const firstRun = pump(first, async effect => {
      if (firstEffect) { firstEffect = false; entered(); await hold; }
      effect(() => {});
    });
    await waiting; // First actual child owns the inherited OFD flock now.
    await assert.rejects(pump(second, async effect => effect(() => {})));
    assert.equal(fakePosts, 0); release(); await firstRun;
    assert.equal(fakePosts, 1);
    // Parent descriptors still retain the acquired lock after child close.
    const whileHeld = await create(); Date.now = () => whileHeld.facts.now_ms;
    await assert.rejects(pump(whileHeld, async effect => effect(() => {})));
    descriptions.forEach(realIO.closePilotRootDescriptors);
    const restarted = await create(); Date.now = () => restarted.facts.now_ms;
    await assert.rejects(pump(restarted, async effect => effect(() => {})));
    assert.equal(fakePosts, 1);
    assert.equal(readdirSync(rootPaths.approvals).filter(name => name.startsWith("approval_")).length, 1);
    assert.equal(readdirSync(rootPaths.journal).filter(name => name.startsWith("dispatch_")).length, 1);
  } finally {
    release?.(); clearTimeout(timeout); Date.now = clock;
    await Promise.all(children.map(terminatePilotNativeEffectWorker));
    descriptions.forEach(realIO.closePilotRootDescriptors); rmSync(root, { recursive: true });
  }
});
