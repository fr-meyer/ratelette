import { realpathSync } from "node:fs";
import { tmpdir } from "node:os";
/** Actual descriptor/HTTP primitives, mocked HTTPS only; zero sockets. */
import { EventEmitter } from "node:events";
import { spawnSync } from "node:child_process";
import { mkdtempSync, mkdirSync, writeFileSync, rmSync, chmodSync, unlinkSync,
  symlinkSync, fstatSync } from "node:fs";
import { join, resolve } from "node:path";
import { mock, test } from "node:test";
import assert from "node:assert/strict";

let requests = [], ended = 0, destroyed = 0, requestMode = "normal", lastRequest;
// This isolated process replaces the source-only runtime lock and all provider transports.
mock.module("../scripts/pilot-native-runtime.mjs", { namedExports: { NATIVE_PILOT_RUNTIME_ENABLED: true } });
mock.module("node:https", { namedExports: { request: (options, listener) => {
  requests.push(options);
  const req = new EventEmitter();
  lastRequest = req;
  req.destroy = () => { destroyed++; if (requestMode !== "hold-close") queueMicrotask(() => req.emit("close")); };
  req.end = bytes => {
    ended++;
    assert.equal(bytes.toString(), '{"synthetic":true}');
    queueMicrotask(() => {
      const response = new EventEmitter(); response.statusCode = 200;
      response.resume = () => {
        if (requestMode === "hold-close") return;
        queueMicrotask(() => { if (requestMode !== "premature-close") response.emit("end"); req.emit("close"); });
      };
      listener(response);
    });
  };
  return req;
} } });
const io = await import("../scripts/pilot-native-effect-io.mjs");
const args = assertCurrent => ({ path: "/listings/demo/overrides", bytes: Buffer.from('{"synthetic":true}'),
  credential: "FAKE-NATIVE-KEY", assertCurrent });

test("actual HTTP constructor uses fixed origin/path/headers and one end", async () => {
  requests = []; ended = destroyed = 0;
  let checks = 0;
  assert.equal(await io.submitPilotPost(args(() => { checks++; })), 200);
  assert.equal(checks, 2); assert.equal(ended, 1); assert.equal(destroyed, 0);
  assert.equal(requests.length, 1);
  assert.equal(requests[0].hostname, "api.pricelabs.co"); assert.equal(requests[0].method, "POST");
  assert.equal(requests[0].path, "/v1/listings/demo/overrides");
  assert.equal(requests[0].headers["X-API-Key"], "FAKE-NATIVE-KEY");
  assert.equal(requests[0].agent, false); assert.equal(requests[0].timeout, 30000);
});
test("raw transport rejects a false or asynchronous assertion before request construction", async () => {
  requests = [];
  for (const assertion of [() => false, async () => {}, () => Promise.reject(Error("revoked"))]) {
    await assert.rejects(io.submitPilotPost(args(assertion)));
  }
  assert.equal(requests.length, 0);
});
test("revocation before request construction performs no HTTP action", async () => {
  requests = []; ended = destroyed = 0;
  await assert.rejects(io.submitPilotPost(args(() => { throw Error("owner-revoked"); })));
  assert.equal(requests.length, 0); assert.equal(ended, 0);
});
test("revocation after construction destroys request without body submission", async () => {
  requests = []; ended = destroyed = 0;
  let checks = 0;
  await assert.rejects(io.submitPilotPost(args(() => { if (++checks === 2) throw Error("owner-revoked"); })));
  assert.equal(requests.length, 1); assert.equal(ended, 0); assert.equal(destroyed, 1);
});
test("header injection and alternate origin paths fail before construction", () => {
  requests = [];
  for (const changed of [{ path: "https://foreign.invalid" }, { credential: "fake\r\nHeader: injected" }]) {
    assert.throws(() => io.submitPilotPost({ ...args(() => {}), ...changed }));
  }
  assert.equal(requests.length, 0);
});
test("abort before construction makes no request", async () => {
  requests = []; ended = destroyed = 0;
  const controller = new AbortController(); controller.abort();
  await assert.rejects(io.submitPilotPost({ ...args(() => {}), signal: controller.signal }));
  assert.equal(requests.length, 0); assert.equal(ended, 0);
});
test("submitted HTTP cancellation waits for actual request closure", async () => {
  requests = []; ended = destroyed = 0; requestMode = "hold-close";
  const controller = new AbortController(); let settled = false;
  const work = io.submitPilotPost({ ...args(() => {}), signal: controller.signal });
  const result = work.then(() => { settled = true; return "resolved"; }, () => { settled = true; return "rejected"; });
  try {
    await new Promise(resolveWait => setImmediate(resolveWait)); controller.abort();
    await new Promise(resolveWait => setImmediate(resolveWait));
    assert.equal(ended, 1); assert.equal(destroyed, 1); assert.equal(settled, false);
    lastRequest.emit("close"); assert.equal(await result, "rejected");
  } finally { lastRequest.emit("close"); await result; requestMode = "normal"; }
});
test("request close before complete response remains unresolved and cannot retry", async () => {
  requests = []; ended = destroyed = 0; requestMode = "premature-close";
  try { await assert.rejects(io.submitPilotPost(args(() => {}))); }
  finally { requestMode = "normal"; }
  assert.equal(ended, 1); assert.equal(requests.length, 1);
});
const withRoots = action => {
  const root = mkdtempSync(join(realpathSync(tmpdir()), "effect-io-")), paths = {};
  for (const role of ["approvals", "journal", "archive"]) {
    paths[role] = join(root, role); mkdirSync(paths[role], { mode: 0o700 });
    writeFileSync(join(paths[role], ".lock"), "", { mode: 0o600 });
  }
  let owned;
  try { action(paths, value => { owned = value; }); }
  finally { if (owned) io.closePilotRootDescriptors(owned); rmSync(root, { recursive: true }); }
};
test("real private root descriptors preserve identity and close explicitly", () => withRoots((paths, own) => {
  const roots = io.openPilotRootDescriptors(paths); own(roots);
  const descriptors = io.pilotInheritedDescriptors(roots);
  assert.equal(descriptors.length, 3);
  for (const entry of descriptors) {
    assert.ok(fstatSync(entry.directory).isDirectory()); assert.ok(fstatSync(entry.lock).isFile());
  }
  io.closePilotRootDescriptors(roots);
  assert.throws(() => io.pilotInheritedDescriptors(roots));
}));
test("root/lock permissions are checked again after descriptor opening", () => withRoots((paths, own) => {
  const roots = io.openPilotRootDescriptors(paths); own(roots);
  chmodSync(join(paths.approvals, ".lock"), 0o644);
  assert.throws(() => io.pilotInheritedDescriptors(roots));
}));
test("symlink lock refuses without replacing it", () => withRoots((paths) => {
  unlinkSync(join(paths.approvals, ".lock"));
  symlinkSync(join(paths.journal, ".lock"), join(paths.approvals, ".lock"));
  assert.throws(() => io.openPilotRootDescriptors(paths));
}));
test("replaced FIFO lock refuses without blocking the native process", () => withRoots((paths) => {
  // Run the actual synchronous reopen in an owned bounded child so a future
  // regression cannot hang this suite or a Gateway event loop.
  const code = `import * as io from ${JSON.stringify(new URL("../scripts/pilot-native-effect-io.mjs", import.meta.url).href)};
    import { renameSync } from "node:fs";
    import { spawnSync } from "node:child_process";
    const paths = JSON.parse(process.argv[1]);
    const roots = io.openPilotRootDescriptors(paths), lock = paths.approvals + "/.lock";
    renameSync(lock, lock + ".retained");
    if (spawnSync("/usr/bin/mkfifo", ["-m", "600", lock], { timeout: 1000 }).status !== 0) throw Error("fixture");
    let refused = false;
    try { io.pilotInheritedDescriptors(roots); } catch { refused = true; }
    finally { io.closePilotRootDescriptors(roots); }
    if (!refused) process.exitCode = 3;`;
  const result = spawnSync(process.execPath, ["--input-type=module", "-e", code, JSON.stringify(paths)],
    { timeout: 3000, encoding: "utf8" });
  assert.equal(result.error, undefined, "lock reopen exceeded owned-child deadline");
  assert.equal(result.status, 0, "lock reopen did not refuse");
}));
test("macOS refuses production descriptor-relative effects", () => {
  if (process.platform !== "darwin") return;
  assert.throws(() => io.writePilotRecord({}, "approvals", "approval_fake.json", Buffer.from("{}"), () => {}));
  assert.throws(() => io.readPilotRecord({}, "approvals", "approval_fake.json"));
});
