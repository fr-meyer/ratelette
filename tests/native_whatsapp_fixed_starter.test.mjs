import { tmpdir } from "node:os";
import { selectNativeTestPython, TEST_PYTHON_VARIABLE } from "./fixtures/native_test_python.mjs";
const testPython = selectNativeTestPython(process.env[TEST_PYTHON_VARIABLE]);
/** Disabled construction/preflight only. Never executes production starter. */
import { createHash } from "node:crypto";
import { closeSync, cpSync, chmodSync, fstatSync, linkSync, mkdtempSync, mkdirSync,
  readFileSync, readdirSync, realpathSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { join, relative, resolve } from "node:path";
import { test } from "node:test";
import assert from "node:assert/strict";
import { createRatelettePilotFixedStarter } from "../scripts/openclaw-whatsapp-pilot-fixed-starter.mjs";
import { openPilotFixedInput } from "../scripts/pilot-native-fixed-inputs.mjs";
import { createRatelettePilotEffectClaim } from "../scripts/openclaw-whatsapp-pilot-adapter.mjs";

const digest = bytes => createHash("sha256").update(bytes).digest("hex");
const route = { account_id: "example-account", agent_id: "example-agent", sender_e164: "+12025550113", receiver_e164: "+12025550111" };
const input = () => ({ route: { accountId: "example-account", agentId: "example-agent" }, message: {
  admission: { accountId: "example-account", account: { enabled: true }, isSelfChat: false,
    conversation: { kind: "direct", id: route.sender_e164 }, sender: { id: route.sender_e164 },
    ingress: { admission: "dispatch", decision: "allow" }, senderAccess: { allowed: true } },
  event: { id: "FIXEDSTARTER", timestamp: 1790766000000, approval: { schemaVersion: "whatsapp.inbound-approval/v1",
    messageId: "FIXEDSTARTER", sentAt: 1790766000000, receivedAt: 1790766000100,
    singleton: true, plainText: true, fromMe: false, forwarded: false,
    text: `APPROVE PILOT ${"a".repeat(64)} 2026-10-08 fixture` } },
  payload: { body: `APPROVE PILOT ${"a".repeat(64)} 2026-10-08 fixture` },
  platform: { senderE164: route.sender_e164, selfE164: route.receiver_e164, fromMe: false } } });

function fixture(context) {
  const directory = realpathSync(mkdtempSync(join(realpathSync(tmpdir()), "fixed-starter-")));
  context.after(() => rmSync(directory, { recursive: true, force: true }));
  const sourceRoot = join(directory, "source"); mkdirSync(sourceRoot);
  cpSync(resolve("src/ratelette"), join(sourceRoot, "ratelette"), {
    recursive: true, filter: path => !path.includes("__pycache__"),
  });
  const packageRoot = join(sourceRoot, "ratelette");
  const files = readdirSync(packageRoot, { recursive: true, withFileTypes: true })
    .filter(entry => entry.isFile() && entry.name.endsWith(".py"))
    .map(entry => join(entry.parentPath, entry.name)).sort()
    .map(path => [relative(packageRoot, path), digest(readFileSync(path))]);
  const python = testPython;
  const operatorPath = join(directory, "operator.json"), credentialPath = join(directory, "fake-key.txt");
  writeFileSync(operatorPath, '{"synthetic":true}\n', { mode: 0o600 });
  writeFileSync(credentialPath, "FAKE-NATIVE-KEY\n", { mode: 0o600 });
  const roots = {};
  for (const role of ["approvals", "journal", "archive"]) { roots[role] = join(directory, role); mkdirSync(roots[role], { mode: 0o700 }); }
  return { directory, credentialPath, operatorPath, config: { enabled: false, route, roots,
    sourceRoot, sourceSha256: digest(JSON.stringify(files)), python: { path: python, sha256: digest(readFileSync(python)) },
    operatorInput: { path: operatorPath, sha256: digest(readFileSync(operatorPath)) },
    fixedInputs: [{ path: credentialPath, sha256: digest(readFileSync(credentialPath)) }], maxDurationMs: 1000 } };
}
test("disabled starter construction and native claim never inspect absent private inputs", async () => {
  const starter = createRatelettePilotFixedStarter({ enabled: false, route, roots: {},
    operatorInput: { path: "/absent" }, fixedInputs: [{ path: "/absent" }], maxDurationMs: 1000 });
  const value = input(); value.executeCurrentEffect = () => { throw Error("must not acquire owner"); };
  assert.deepEqual(await starter.claimInboundMessage(value), { handled: true, code: "pilot-runner-disabled" });
  assert.equal(starter.runtime_enabled, false);
  assert.throws(starter.verifyFixedInputs);
});
test("fixed disabled preflight detects pins and leaves every durable root empty", context => {
  const { config, operatorPath } = fixture(context);
  const starter = createRatelettePilotFixedStarter(config);
  assert.deepEqual(starter.verifyFixedInputs(), { verified: true, runtime_enabled: false });
  config.operatorInput.sha256 = "0".repeat(64);
  assert.equal(starter.verifyFixedInputs().verified, true);
  Object.values(config.roots).forEach(path => assert.deepEqual(readdirSync(path), []));
  writeFileSync(operatorPath, "changed"); assert.throws(starter.verifyFixedInputs);
});
test("pinned private read rejects permissions, aliases, hardlinks and changed bytes", context => {
  const { config, directory, credentialPath } = fixture(context), pin = config.fixedInputs[0];
  const owned = openPilotFixedInput(pin);
  try { assert.equal(owned.bytes.toString(), "FAKE-NATIVE-KEY\n"); assert.ok(fstatSync(owned.fd).isFile()); }
  finally { closeSync(owned.fd); }
  chmodSync(credentialPath, 0o644); assert.throws(() => openPilotFixedInput(pin)); chmodSync(credentialPath, 0o600);
  const alias = join(directory, "alias"); symlinkSync(credentialPath, alias);
  assert.throws(() => openPilotFixedInput({ ...pin, path: alias })); rmSync(alias);
  linkSync(credentialPath, alias); assert.throws(() => openPilotFixedInput(pin)); rmSync(alias);
  writeFileSync(credentialPath, "changed"); assert.throws(() => openPilotFixedInput(pin));
});
test("claim captures fixed route and forwards only the separate native capability", async () => {
  const mutable = { ...route }; let received;
  const capability = async () => {};
  const claim = createRatelettePilotEffectClaim({ route: mutable, enabled: true,
    dispatch: async (payload, owner) => { received = { payload, owner }; } });
  mutable.agent_id = "caller-change";
  const value = input(); value.executeCurrentEffect = capability;
  value.message.payload.executeCurrentEffect = "DTO-forgery";
  assert.equal((await claim(value)).code, "pilot-attempt-recorded-manual-review");
  assert.equal(received.owner.executeCurrentEffect, capability);
  assert.equal(received.payload.agent_id, route.agent_id);
  assert.equal("executeCurrentEffect" in received.payload, false);
  const without = input(); without.message.executeCurrentEffect = capability;
  assert.equal((await claim(without)).code, "pilot-attempt-blocked-or-unresolved");
});

test("source-only runtime refuses enablement before private inputs or provider transport", async context => {
  const { config } = fixture(context);
  assert.throws(() => createRatelettePilotFixedStarter({ ...config, enabled: true }));
  const { submitPilotPost } = await import("../scripts/pilot-native-effect-io.mjs");
  let checks = 0;
  assert.throws(() => submitPilotPost({ path: "/listings/demo/overrides",
    bytes: Buffer.from("{}"), credential: "SYNTHETIC", assertCurrent: () => { checks++; } }));
  assert.equal(checks, 0);
});
