import { realpathSync } from "node:fs";
import { tmpdir } from "node:os";
import { selectNativeTestPython, TEST_PYTHON_VARIABLE } from "./fixtures/native_test_python.mjs";
const testPython = selectNativeTestPython(process.env[TEST_PYTHON_VARIABLE]);
/** Offline protocol/runner proof. Mac FS stand-in is not Linux qualification. */
import { spawn } from "node:child_process";
import { createHash } from "node:crypto";
import { once } from "node:events";
import { mkdtempSync, mkdirSync, openSync, closeSync, writeFileSync, readFileSync,
  rmSync, constants as C, fsyncSync, statSync, readdirSync } from "node:fs";
import { join, resolve } from "node:path";
import { createInterface } from "node:readline";
import { mock, test } from "node:test";
import assert from "node:assert/strict";

const paths = new WeakMap();
let fakePosts = 0, live = true, failureName = null;
// Dedicated test-only synchronous FS/fake HTTP replacements. No sockets.
mock.module("../scripts/pilot-native-effect-io.mjs", { namedExports: {
  readPilotRecord: (roots, role, name) => readFileSync(join(paths.get(roots), role, name)),
  writePilotRecord: (roots, role, name, bytes, guard) => {
    guard();
    const fd = openSync(join(paths.get(roots), role, name), C.O_CREAT | C.O_EXCL | C.O_WRONLY | C.O_NOFOLLOW, 0o600);
    try {
      if (failureName && name.startsWith(failureName)) {
        writeFileSync(fd, bytes.subarray(0, 10));
        throw Error("fixture-partial-failure");
      }
      guard(); writeFileSync(fd, bytes); guard(); fsyncSync(fd);
    } finally { closeSync(fd); }
  },
  submitPilotPost: ({ path, bytes, credential, assertCurrent }) => {
    assertCurrent();
    assert.equal(path, "/listings/demo/overrides");
    assert.equal(credential, "FAKE-NATIVE-KEY");
    assert.ok(Buffer.isBuffer(bytes));
    fakePosts++;
    return Promise.resolve(200);
  },
} });
const { createPilotNativeEffectSession } = await import("../scripts/openclaw-whatsapp-pilot-effects.mjs");
const { parseEffectJson } = await import("../scripts/pilot-native-effect-protocol.mjs");
// Query suffix loads the real descriptor opener separately from test mocks.
const realIO = await import("../scripts/pilot-native-effect-io.mjs?descriptor-proof");
const fixtureTmp = realpathSync(tmpdir());
const workerFile = resolve("tests/fixtures/native_effect_worker.py");
const run = async ({ revokeBefore = null, corruptPost = false, partial = null,
  alteredPacket = false, childHeaders = false, replay = false, expireBeforePost = false } = {}) => {
  const root = mkdtempSync(join(fixtureTmp, "native-effects-"));
  const rootPaths = {};
  for (const role of ["approvals", "journal", "archive"]) {
    const path = join(root, role); mkdirSync(path, { mode: 0o700 });
    writeFileSync(join(path, ".lock"), "", { mode: 0o600 }); rootPaths[role] = path;
  }
  const roots = realIO.openPilotRootDescriptors(rootPaths);
  paths.set(roots, root);
  const descriptors = realIO.pilotInheritedDescriptors(roots);
  const child = spawn(testPython, ["-B", workerFile, root], {
    env: { PATH: "/usr/bin:/bin", TMPDIR: fixtureTmp,
      PYTHONPATH: resolve("src") + ":" + resolve("tests"), PYTHONDONTWRITEBYTECODE: "1" },
    stdio: ["pipe", "pipe", "pipe", ...descriptors.flatMap(x => [x.directory, x.lock])],
  });
  const terminal = once(child, "close"), lines = createInterface({ input: child.stdout });
  let session, facts, attempts = [], clock = Date.now, stderr = "";
  child.stderr.on("data", data => { stderr += String(data); });
  live = true; fakePosts = 0; failureName = partial;
  const timeout = setTimeout(() => { child.kill(); }, 90000);
  try {
    for await (const line of lines) {
      const frame = JSON.parse(line);
      if (frame.kind === "fixture-ready") {
        Date.now = () => frame.now_ms;
        session = createPilotNativeEffectSession({ roots, packetBytes: Buffer.from(frame.packet, "base64"),
          bodyBytes: Buffer.from(frame.body, "base64"), messageId: frame.message_id,
          credential: "FAKE-NATIVE-KEY", attemptId: "a".repeat(32),
          executeCurrentEffect: async effect => {
            // Native capability contract: reacquire after awaits; synchronous
            // guard is usable only during the actual effect callback.
            await Promise.resolve();
            let scoped = true;
            const guard = () => { if (!scoped || !live) throw Error("fixture-owner-revoked"); };
            try { guard(); effect(guard); } finally { scoped = false; }
          } });
        child.stdin.write("START\n");
      } else if (frame.kind === "effect-request") {
        attempts.push(frame.operation + ":" + (frame.name ?? ""));
        if (revokeBefore === frame.operation || (revokeBefore && frame.name?.startsWith(revokeBefore))) live = false;
        if (corruptPost && frame.operation === "post") frame.data = Buffer.from("{}").toString("base64");
        if (alteredPacket && frame.name?.startsWith("approval_")) {
          const record = JSON.parse(Buffer.from(frame.data, "base64")); record.packet_hash = "0".repeat(64);
          frame.data = Buffer.from(JSON.stringify(record)).toString("base64");
        }
        if (childHeaders && frame.operation === "post") frame.headers = { "X-API-Key": "CHILD-KEY" };
        if (expireBeforePost && frame.operation === "post") Date.now = () => Number.MAX_SAFE_INTEGER;
        try {
          const response = await session.accept(Buffer.from(JSON.stringify(frame)));
          if (replay) await session.accept(Buffer.from(JSON.stringify(frame)));
          child.stdin.write(JSON.stringify(response) + "\n");
        }
        catch { child.stdin.end("{}\n"); }
      } else facts = frame;
    }
    const [code] = await terminal;
    assert.equal(code, 0, stderr.slice(0, 200));
    const result = { facts, fakePosts, attempts,
      files: Object.fromEntries(Object.entries(rootPaths).map(([role, path]) => [role,
        readdirSync(path).filter(name => name !== ".lock").map(name => ({ name, size: statSync(join(path, name)).size }))])) };
    return result;
  } finally {
    clearTimeout(timeout); Date.now = clock; session?.close();
    if (child.exitCode === null && child.signalCode === null) { child.kill(); await terminal; }
    realIO.closePilotRootDescriptors(roots); rmSync(root, { recursive: true });
  }
};

test("real Python runner delegates all records and exactly one fake native POST", async () => {
  const result = await run();
  assert.equal(result.facts.kind, "fixture-done", JSON.stringify(result));
  assert.equal(result.fakePosts, 1); assert.equal(result.facts.python_fake_posts, 0);
  assert.equal(result.facts.phase, "accepted-unverified"); assert.equal(result.facts.live_pilot_complete, false);
  assert.equal(result.files.approvals.length, 3); assert.equal(result.files.journal.length, 4);
  assert.equal(result.files.archive.length, 2);
});
for (const boundary of ["approval_", "execution_", "dispatch_", "post"]) {
  test(`owner revoked after private pipe wait before ${boundary} blocks that effect`, async () => {
    const result = await run({ revokeBefore: boundary });
    assert.equal(result.facts.kind, "fixture-stopped"); assert.equal(result.fakePosts, 0);
    const role = boundary === "approval_" ? "approvals" : "journal";
    if (boundary !== "post") assert.equal(result.files[role].filter(x => x.name.startsWith(boundary)).length, 0);
    if (boundary === "post") assert.equal(result.files.journal.filter(x => x.name.startsWith("dispatch_")).length, 1);
  });
}
test("altered child body cannot issue native HTTP", async () => {
  const result = await run({ corruptPost: true });
  assert.equal(result.fakePosts, 0); assert.equal(result.facts.kind, "fixture-stopped");
});
test("partial approval record remains permanently visible without POST", async () => {
  const result = await run({ partial: "approval_" });
  assert.equal(result.fakePosts, 0); assert.equal(result.files.approvals.length, 1);
  assert.equal(result.files.approvals[0].size, 10);
});
test("private JSON refuses duplicate keys, nonfinite numbers and excessive depth", () => {
  for (const value of ['{"sequence":1,"sequence":2}', '{"x":1e999}', '['.repeat(66) + '0' + ']'.repeat(66)]) {
    assert.throws(() => parseEffectJson(Buffer.from(value)));
  }
});
for (const option of ["alteredPacket", "childHeaders", "replay", "expireBeforePost"]) {
  test(`${option} refuses before native POST`, async () => {
    const result = await run({ [option]: true });
    assert.equal(result.fakePosts, 0); assert.equal(result.facts.kind, "fixture-stopped");
  });
}
test("owner loss after POST preserves dispatch and prevents receipt/archive effects", async () => {
  const result = await run({ revokeBefore: "receipt_" });
  assert.equal(result.fakePosts, 1); assert.equal(result.facts.kind, "fixture-stopped");
  assert.equal(result.files.journal.filter(x => x.name.startsWith("dispatch_")).length, 1);
  assert.equal(result.files.journal.filter(x => x.name.startsWith("receipt_")).length, 0);
  assert.equal(result.files.archive.length, 0);
});

const windowSession = ({ start, end, assertion = () => {} }) => {
  const bodyBytes = Buffer.from('{}'), request = { body: {}, method: "POST", path: "/listings/demo/overrides" };
  const request_hash = createHash("sha256").update(JSON.stringify(request)).digest("hex");
  const packet = { schema_version: "ratelette.pilot_decision_packet/v1", mode: "review-only",
    decision: "pending-separate-live-approval", plan_hash: "1".repeat(64), approval_entry_hash: "2".repeat(64),
    request_hash, execution_id: "window-fixture", request, window_start: start, window_end: end,
    writes_enabled: false, provider_writes_enabled: false, source_authentication_proven: false,
    automatic_retry_allowed: false, rollback_authorized: false, live_pilot_complete: false, automation_ready: false };
  return createPilotNativeEffectSession({ roots: {}, packetBytes: Buffer.from(JSON.stringify(packet)), bodyBytes,
    messageId: "WINDOWFIXTURE", credential: "FAKE-NATIVE-KEY", attemptId: "b".repeat(32),
    executeCurrentEffect: async effect => { effect(assertion); } });
};
const observe = Buffer.from(JSON.stringify({ schema_version: "ratelette.native_pilot_effects/v1",
  kind: "effect-request", attempt_id: "b".repeat(32), sequence: 1, operation: "observe" }));
test("direct session refuses boolean and Promise assertions even inside the packet window", async () => {
  const clock = Date.now;
  try {
    Date.now = () => Date.parse("2026-10-08T10:00:10Z");
    for (const assertion of [() => false, () => true, async () => {}, () => Promise.reject(Error("revoked"))]) {
      const session = windowSession({ start: "2026-10-08T10:00:00Z", end: "2026-10-08T10:01:00Z", assertion });
      await assert.rejects(session.accept(observe), /pilot-native-effect-blocked-or-unresolved/);
    }
  } finally { Date.now = clock; }
});
test("fractional start refuses its earlier millisecond and accepts first wholly inside millisecond", async () => {
  const clock = Date.now;
  const window = { start: "2026-10-08T10:00:00.000500+00:00", end: "2026-10-08T10:01:00+00:00" };
  try {
    Date.now = () => Date.parse("2026-10-08T10:00:00.000Z");
    await assert.rejects(windowSession(window).accept(observe));
    Date.now = () => Date.parse("2026-10-08T10:00:00.001Z");
    assert.equal((await windowSession(window).accept(observe)).status, "committed");
  } finally { Date.now = clock; }
});
test("one timestamp sample prevents after-end/before-start rollback from passing a guard", async () => {
  const clock = Date.now;
  try {
    let count = 0;
    Date.now = () => Date.parse(++count === 1 ? "2026-10-08T10:02:00Z" : "2026-10-08T09:59:00Z");
    await assert.rejects(windowSession({ start: "2026-10-08T10:00:00Z", end: "2026-10-08T10:01:00Z" }).accept(observe));
    assert.equal(count, 1);
  } finally { Date.now = clock; }
});
test("fractional end closes conservatively and raw windows cannot exceed ten minutes", async () => {
  const clock = Date.now;
  try {
    const window = { start: "2026-10-08T10:00:00Z", end: "2026-10-08T10:01:00.000500+00:00" };
    Date.now = () => Date.parse("2026-10-08T10:00:59.999Z");
    assert.equal((await windowSession(window).accept(observe)).status, "committed");
    Date.now = () => Date.parse("2026-10-08T10:01:00.000Z");
    await assert.rejects(windowSession(window).accept(observe));
    assert.throws(() => windowSession({ start: "2026-10-08T10:00:00Z", end: "2026-10-08T10:10:00.000500+00:00" }));
  } finally { Date.now = clock; }
});
test("invalid private inputs and JSON return only the fixed safe category", () => {
  for (const value of [undefined, {}, { packetBytes: Buffer.from('{"PRIVATE":'), bodyBytes: Buffer.from('{}') }]) {
    assert.throws(() => createPilotNativeEffectSession(value), { message: "pilot-native-effect-blocked-or-unresolved" });
  }
  assert.throws(() => parseEffectJson(Buffer.from('{"PRIVATE":')), { message: "pilot-native-effect-blocked-or-unresolved" });
});
