import { selectNativeTestPython, TEST_PYTHON_VARIABLE } from "./fixtures/native_test_python.mjs";
const testPython = selectNativeTestPython(process.env[TEST_PYTHON_VARIABLE]);
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { once } from "node:events";
import { cpSync, mkdtempSync, mkdirSync, readFileSync, readdirSync, realpathSync, renameSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, relative, resolve } from "node:path";
import { test } from "node:test";
import { createRatelettePilotDisabledBootstrap } from "../scripts/openclaw-whatsapp-pilot-bootstrap.mjs";

const digest = bytes => createHash("sha256").update(bytes).digest("hex");

function fixture(context) {
  const directory = realpathSync(mkdtempSync(join(tmpdir(), "ratelette-disabled-bootstrap-")));
  context.after(() => rmSync(directory, { recursive: true, force: true }));
  const sourceRoot = join(directory, "source");
  mkdirSync(sourceRoot);
  cpSync(resolve(import.meta.dirname, "../src/ratelette"), join(sourceRoot, "ratelette"), {
    recursive: true, filter: path => !path.includes("__pycache__"),
  });
  const packageRoot = join(sourceRoot, "ratelette");
  const files = readdirSync(packageRoot, { recursive: true, withFileTypes: true })
    .filter(entry => entry.isFile() && entry.name.endsWith(".py"))
    .map(entry => join(entry.parentPath, entry.name))
    .sort()
    .map(path => [relative(packageRoot, path), digest(readFileSync(path))]);
  const inputPath = join(directory, "synthetic-fixed-input.json");
  writeFileSync(inputPath, "{\"synthetic\":true}\n", { mode: 0o600 });
  const roots = ["approvals", "journal", "archive"].map(name => join(directory, name));
  roots.forEach(path => mkdirSync(path, { mode: 0o700 }));
  const pythonPath = testPython;
  const config = { enabled: false, sourceRoot, sourceSha256: digest(JSON.stringify(files)),
    python: { path: pythonPath, sha256: digest(readFileSync(pythonPath)) },
    privateInputs: [{ path: inputPath, sha256: digest(readFileSync(inputPath)) }], roots };
  return { config, directory, packageRoot, inputPath };
}

test("disabled dispatch never reads absent operator paths and cannot be enabled by a message", async () => {
  const bootstrap = createRatelettePilotDisabledBootstrap({ enabled: false });
  await assert.rejects(bootstrap.dispatch(Object.freeze({ enabled: true, launchWorker: "caller" })), /bridge-disabled/);
  assert.throws(() => createRatelettePilotDisabledBootstrap({ enabled: true }), /bootstrap-blocked/);
});

test("fixed pins detect input/source/cache/root changes before child launch", context => {
  const { config, directory, packageRoot, inputPath } = fixture(context);
  const bootstrap = createRatelettePilotDisabledBootstrap(config);
  assert.deepEqual(bootstrap.verifyFixedInputs(), { verified: true, runtime_enabled: false });
  const overlapping = structuredClone(config);
  overlapping.roots[1] = join(overlapping.roots[0], "nested-journal");
  assert.throws(createRatelettePilotDisabledBootstrap(overlapping).verifyFixedInputs, /bootstrap-blocked/);
  const shadow = join(config.sourceRoot, "ssl.py");
  writeFileSync(shadow, "raise RuntimeError('unowned import')\n");
  assert.throws(bootstrap.launchDisabledWorker, /bootstrap-blocked/);
  rmSync(shadow);
  const outside = join(directory, "outside-package");
  renameSync(packageRoot, outside);
  symlinkSync(outside, packageRoot, "dir");
  assert.throws(bootstrap.launchDisabledWorker, /bootstrap-blocked/);
  rmSync(packageRoot);
  renameSync(outside, packageRoot);
  config.privateInputs[0].sha256 = "0".repeat(64); // copied operator config cannot alter the closure
  assert.equal(bootstrap.verifyFixedInputs().verified, true);
  writeFileSync(inputPath, "changed\n");
  assert.throws(bootstrap.launchDisabledWorker, /bootstrap-blocked/);
  writeFileSync(inputPath, "{\"synthetic\":true}\n");
  mkdirSync(join(packageRoot, "__pycache__"));
  assert.throws(bootstrap.launchDisabledWorker, /bootstrap-blocked/);
  rmSync(join(packageRoot, "__pycache__"), { recursive: true });
  writeFileSync(join(packageRoot, "pilot_native_bootstrap.py"), "raise RuntimeError('changed source')\n");
  assert.throws(bootstrap.launchDisabledWorker, /bootstrap-blocked/);
});

test("the fixed fresh isolated Python child refuses before private input or durable-root effects", async context => {
  const { config } = fixture(context);
  const bootstrap = createRatelettePilotDisabledBootstrap(config);
  const worker = bootstrap.launchDisabledWorker();
  const terminal = once(worker, "close");
  context.after(async () => {
    if (worker.exitCode === null && worker.signalCode === null && worker.pid > 0) {
      worker.kill("SIGTERM");
      await terminal;
    }
  });
  let output = "";
  let errors = "";
  worker.stdout.setEncoding("utf8");
  worker.stderr.setEncoding("utf8");
  worker.stdout.on("data", chunk => { output += chunk; });
  worker.stderr.on("data", chunk => { errors += chunk; });
  worker.stdin.end(JSON.stringify({ schema_version: "ratelette.native_pilot_bridge/v1", kind: "invoke",
    attempt_id: "a".repeat(32), payload: { runtime_enabled: true, roots: ["caller-controlled"] } }) + "\n");
  const [code, signal] = await terminal;
  assert.equal(code, 0, errors);
  assert.equal(signal, null);
  assert.deepEqual(JSON.parse(output), { schema_version: "ratelette.native_pilot_bridge/v1", kind: "complete",
    attempt_id: "a".repeat(32), outcome: "blocked-or-unresolved" });
  config.roots.forEach(path => assert.deepEqual(readdirSync(path), []));
  assert.equal(bootstrap.verifyFixedInputs().verified, true);
  const second = bootstrap.launchDisabledWorker();
  const secondClose = once(second, "close");
  assert.notEqual(second.pid, worker.pid);
  second.stdout.resume(); second.stderr.resume(); second.stdin.end();
  assert.equal((await secondClose)[0], 0);
});
