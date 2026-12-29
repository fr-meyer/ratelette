import { tmpdir } from "node:os";
/** Actual starter -> operator binder -> REST collector -> guarded runner.
 * Test-only spawn wrapper injects fake provider/package loaders in the child.
 * All native writes/POSTs are fixture effects, not deployed/native acceptance.
 */
import { spawn as realSpawn, spawnSync, ChildProcess } from "node:child_process";
import { createHash } from "node:crypto";
import { closeSync, constants as C, cpSync, fstatSync, fsyncSync, mkdtempSync,
  mkdirSync, openSync, readFileSync, readdirSync, realpathSync, rmSync, writeFileSync, chmodSync } from "node:fs";
import { join, relative, resolve } from "node:path";
import { mock, test } from "node:test";
import assert from "node:assert/strict";
import { selectNativeTestPython, TEST_PYTHON_VARIABLE } from "./fixtures/native_test_python.mjs";

const digest = bytes => createHash("sha256").update(bytes).digest("hex");
const python = selectNativeTestPython(process.env[TEST_PYTHON_VARIABLE]);
const fixtureFile = resolve("tests/fixtures/native_rest_operator_worker.py");
const tmp = realpathSync(tmpdir()), descriptions = new WeakMap();
let state;
// This isolated process replaces the source-only runtime lock and all provider transports.
mock.module("../scripts/pilot-native-runtime.mjs", { namedExports: { NATIVE_PILOT_RUNTIME_ENABLED: true } });
const realIO = await import("../scripts/pilot-native-effect-io.mjs?rest-adapter-fixture");
const realFixed = await import("../scripts/pilot-native-fixed-inputs.mjs?rest-adapter-fixture");
mock.module("../scripts/pilot-native-fixed-inputs.mjs", { namedExports: {
  openPilotFixedInput: pin => {
    const input = realFixed.openPilotFixedInput(pin);
    state.opened.push(input.fd);
    if (state.revokeAtCredential && pin.path === state.credentialPath) state.live = false;
    return input;
  },
} });
mock.module("../scripts/pilot-native-effect-io.mjs", { namedExports: {
  openPilotRootDescriptors: paths => {
    const roots = realIO.openPilotRootDescriptors(paths); descriptions.set(roots, paths); return roots;
  },
  pilotInheritedDescriptors: realIO.pilotInheritedDescriptors,
  closePilotRootDescriptors: roots => {
    assert.ok(state.children.every(child => child.exitCode !== null || child.signalCode !== null), "join child before root close");
    realIO.closePilotRootDescriptors(roots);
  },
  readPilotRecord: (roots, role, name) => readFileSync(join(descriptions.get(roots)[role], name)),
  writePilotRecord: (roots, role, name, bytes, guard) => {
    guard();
    const fd = openSync(join(descriptions.get(roots)[role], name), C.O_CREAT | C.O_EXCL | C.O_WRONLY | C.O_NOFOLLOW, 0o600);
    try { guard(); writeFileSync(fd, bytes); guard(); fsyncSync(fd); }
    finally { closeSync(fd); }
  },
  submitPilotPost: ({ path, credential, assertCurrent }) => {
    assertCurrent(); assert.equal(path, "/listings/demo/overrides");
    assert.equal(credential, "FAKE-NATIVE-KEY"); state.posts++; return Promise.resolve(200);
  },
} });
mock.module("node:child_process", { namedExports: { ChildProcess, spawn: (command, args, options) => {
  assert.equal(command, python);
  assert.deepEqual(args.slice(0, 4), ["-I", "-S", "-B", "-c"]);
  assert.ok(args[4].includes("serve_operator_bound_worker"));
  assert.equal(options.stdio.length, 12);
  assert.deepEqual(Object.keys(options.env).sort(), ["LANG", "PATH"]);
  assert.ok(!args.some(value => value.includes("FAKE-NATIVE-SECRET")));
  // Only this test wrapper can inject the fixture; fixed production code has
  // no callback, path, environment, argv or operator transport override.
  const code = "import sys,runpy;sys.path.insert(0,sys.argv[1]);sys.path.insert(0," +
    JSON.stringify(resolve("tests")) + ");runpy.run_path(" + JSON.stringify(fixtureFile) +
    ")[\"serve_fixture\"](sys.argv[2]," + JSON.stringify(state.reportPath) + ")";
  // The fixture uses temporary roots. The fixed worker itself receives no TMPDIR.
  const child = realSpawn(command, [...args.slice(0, 4), code, ...args.slice(5)],
    { ...options, env: { ...options.env, TMPDIR: tmp } });
  state.children.push(child);
  child.stderr.on("data", bytes => { state.stderr += bytes.toString(); });
  return child;
} } });
const { createRatelettePilotFixedStarter } = await import("../scripts/openclaw-whatsapp-pilot-fixed-starter.mjs");

function facts() {
  const result = spawnSync(python, ["-B", fixtureFile, "prepare"], {
    cwd: process.cwd(), timeout: 30000, encoding: "utf8",
    env: { PATH: "/usr/bin:/bin", TMPDIR: tmp, PYTHONDONTWRITEBYTECODE: "1",
      PYTHONPATH: resolve("src") + ":" + resolve("tests") },
  });
  assert.equal(result.status, 0, result.stderr);
  return JSON.parse(result.stdout);
}

function setup(context, change = () => {}) {
  const root = realpathSync(mkdtempSync(join(tmp, "native-rest-starter-")));
  context.after(() => rmSync(root, { recursive: true, force: true }));
  const value = facts();
  const sourceRoot = join(root, "source"); mkdirSync(sourceRoot);
  cpSync(resolve("src/ratelette"), join(sourceRoot, "ratelette"), {
    recursive: true, filter: path => !path.includes("__pycache__"),
  });
  const packageRoot = join(sourceRoot, "ratelette");
  const files = readdirSync(packageRoot, { recursive: true, withFileTypes: true })
    .filter(entry => entry.isFile() && entry.name.endsWith(".py"))
    .map(entry => join(entry.parentPath, entry.name)).sort()
    .map(path => [relative(packageRoot, path), digest(readFileSync(path))]);
  const pin = (name, bytes) => {
    const path = join(root, name); writeFileSync(path, bytes, { mode: 0o600 });
    return { path, sha256: digest(bytes) };
  };
  const credential = pin("fake-pricelabs.txt", Buffer.from("FAKE-NATIVE-KEY\n"));
  const nowistay = pin("fake-nowistay.json", Buffer.from(JSON.stringify({ client_id: "FAKE-NATIVE-CLIENT", client_secret: "FAKE-NATIVE-SECRET" })));
  const roots = {};
  for (const role of ["approvals", "journal", "archive"]) {
    roots[role] = join(root, role); mkdirSync(roots[role], { mode: 0o700 });
    writeFileSync(join(roots[role], ".lock"), "", { mode: 0o600 });
  }
  const operator = { schema_version: "ratelette.native_pilot_starter/v1", route: value.route,
    roots, packet: value.packet, body: value.body, credential, package: {}, safety: {}, evidence: {},
    collector: { listing_id: value.scope.listing_id, pms: value.scope.pms, property_id: value.scope.property_id,
      currency: value.scope.currency, timeout_seconds: 2, nowistay_credentials: nowistay }, reason: "synthetic bounds" };
  const configuration = { enabled: true, route: value.route, roots, sourceRoot,
    sourceSha256: digest(JSON.stringify(files)), python: { path: python, sha256: digest(readFileSync(python)) },
    fixedInputs: [credential, nowistay], maxDurationMs: 30000 };
  state = { live: true, posts: 0, children: [], opened: [], stderr: "", credentialPath: nowistay.path,
    reportPath: join(root, "fixture-report.json"), revokeAtCredential: false };
  change({ operator, configuration, nowistay, state });
  configuration.operatorInput = pin("operator.json", Buffer.from(JSON.stringify(operator)));
  const route = value.route;
  const input = { route: { accountId: route.account_id, agentId: route.agent_id }, message: {
    admission: { accountId: route.account_id, account: { enabled: true }, isSelfChat: false,
      conversation: { kind: "direct", id: route.sender_e164 }, sender: { id: route.sender_e164 },
      ingress: { admission: "dispatch", decision: "allow" }, senderAccess: { allowed: true } },
    event: { id: value.message_id, timestamp: value.sent_at_ms, approval: {
      schemaVersion: "whatsapp.inbound-approval/v1", messageId: value.message_id,
      sentAt: value.sent_at_ms, receivedAt: value.received_at_ms, singleton: true, plainText: true,
      fromMe: false, forwarded: false, text: value.text } },
    payload: { body: value.text }, platform: { senderE164: route.sender_e164, selfE164: route.receiver_e164, fromMe: false } },
    executeCurrentEffect: async effect => {
      let scoped = true;
      const guard = () => { if (!scoped || !state.live) throw Error("fixture-owner-revoked"); };
      try { guard(); effect(guard); } finally { scoped = false; }
    } };
  return { configuration, input, roots, value };
}

async function run(context, change) {
  const fixture = setup(context, change), previousNow = Date.now;
  Date.now = () => fixture.value.now_ms;
  let result;
  try { result = await createRatelettePilotFixedStarter(fixture.configuration).claimInboundMessage(fixture.input); }
  finally { Date.now = previousNow; }
  for (const fd of state.opened) assert.throws(() => fstatSync(fd), { code: "EBADF" });
  assert.ok(state.children.every(child => child.exitCode !== null || child.signalCode !== null));
  assert.ok(!state.stderr.includes("FAKE-NATIVE-SECRET"));
  const report = state.children.length ? JSON.parse(readFileSync(state.reportPath)) : null;
  const files = Object.fromEntries(Object.entries(fixture.roots).map(([role, path]) =>
    [role, readdirSync(path).filter(name => name !== ".lock")]));
  return { result, report, posts: state.posts, children: state.children.length, files };
}

test("actual JS starter and Python operator binding construct the exact REST collector with fake providers", async context => {
  const result = await run(context);
  assert.equal(result.result.code, "pilot-attempt-recorded-manual-review");
  assert.equal(result.posts, 1); assert.equal(result.children, 1);
  assert.equal(result.report.client_constructions, 1); assert.equal(result.report.python_posts, 0);
  // The real runner collects before admission, at writer preflight and after.
  assert.deepEqual(result.report.nowistay_methods, ["POST", "GET", "GET", "GET"]);
  // Three full snapshots plus the writer's separate overrides read.
  assert.equal(result.report.pricelabs_reads, 10);
  assert.equal(result.files.approvals.length, 3); assert.equal(result.files.journal.length, 4);
  assert.deepEqual(result.files.archive.sort(), ["after_attempt_guarded-synthetic-1.json", "archive_guarded-synthetic-1.json"]);
});

for (const [name, change] of [
  ["missing credential pin", ({ configuration }) => { configuration.fixedInputs.pop(); }],
  ["wrong packet property", ({ operator }) => { operator.collector.property_id = "42"; }],
  ["caller scope override", ({ operator }) => { operator.collector.required_scopes = ["properties.read"]; }],
  ["changed credential hash", ({ nowistay }) => { writeFileSync(nowistay.path, "changed"); }],
  ["public credential mode", ({ nowistay }) => { chmodSync(nowistay.path, 0o644); }],
  ["revoked owner after credential open", ({ state }) => { state.revokeAtCredential = true; }],
]) {
  test(`${name} refuses before child launch, provider reads or approval consumption`, async context => {
    const result = await run(context, change);
    assert.equal(result.result.code, "pilot-attempt-blocked-or-unresolved");
    assert.equal(result.children, 0); assert.equal(result.posts, 0);
    assert.ok(Object.values(result.files).every(files => files.length === 0));
  });
}

for (const [name, bytes] of [
  ["malformed private JSON", Buffer.from("{")],
  ["missing private secret", Buffer.from('{"client_id":"FAKE"}')],
  ["extra private scope", Buffer.from('{"client_id":"FAKE","client_secret":"FAKE","scope":"properties.read"}')],
  ["duplicate private secret", Buffer.from('{"client_id":"FAKE","client_secret":"one","client_secret":"two"}')],
]) {
  test(`${name} refuses inside actual operator worker before any provider or approval effect`, async context => {
    const result = await run(context, ({ nowistay }) => {
      writeFileSync(nowistay.path, bytes); nowistay.sha256 = digest(bytes);
    });
    assert.equal(result.result.code, "pilot-attempt-blocked-or-unresolved");
    assert.equal(result.children, 1); assert.equal(result.posts, 0);
    assert.equal(result.report.client_constructions, 0);
    assert.equal(result.report.pricelabs_reads, 0); assert.deepEqual(result.report.nowistay_methods, []);
    assert.ok(Object.values(result.files).every(files => files.length === 0));
  });
}
