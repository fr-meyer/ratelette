/** Selector tests run only the explicitly chosen installed interpreter. */
import { realpathSync } from "node:fs";
import { resolve } from "node:path";
import { test } from "node:test";
import assert from "node:assert/strict";
import { selectNativeTestPython, TEST_PYTHON_VARIABLE } from "./fixtures/native_test_python.mjs";

const selection = process.env[TEST_PYTHON_VARIABLE];
const installedPython = selectNativeTestPython(selection);
const accepted = stdout => ({ status: 0, signal: null, stdout, stderr: "" });

test("explicit installed Python >=3.10 is selected and canonicalized", () => {
  assert.equal(installedPython, realpathSync(selection));
  assert.equal(selectNativeTestPython(installedPython), installedPython);
});

test("missing, relative, nonexistent, directory and non-executable paths fail before probing", () => {
  let probes = 0;
  const probe = () => { probes++; throw Error("must not execute an unselected path"); };
  for (const value of [undefined, "", "python3", 42, "/no-such-native-test-python", resolve("tests"),
    resolve("tests/native_test_python.test.mjs")]) {
    assert.throws(() => selectNativeTestPython(value, { probe }), /native-test-python-(missing-selection|invalid-path)/);
  }
  assert.equal(probes, 0);
});

test("isolated version probe is bounded and receives only a fixed non-secret environment", () => {
  let calls = 0;
  const probe = (command, args, options) => {
    calls++;
    assert.equal(command, installedPython);
    assert.deepEqual(args.slice(0, 4), ["-I", "-S", "-B", "-c"]);
    assert.deepEqual(options.env, { PATH: "/usr/bin:/bin" });
    assert.equal(options.shell, false); assert.equal(options.timeout, 3000);
    assert.equal(options.maxBuffer, 4096);
    return accepted("[3,10,0]\n");
  };
  assert.equal(selectNativeTestPython(installedPython, { probe }), installedPython);
  assert.equal(calls, 1);
});

test("old and malformed interpreter versions fail clearly", () => {
  for (const stdout of ["[3,9,99]", "[2,7,18]", "not-python", "{}", "[3,10]", "[3,true,0]", "[3,10,-1]"]) {
    assert.throws(() => selectNativeTestPython(installedPython, { probe: () => accepted(stdout) }), /native-test-python-invalid-version/);
  }
});

test("failed, signalled, timed-out and throwing probes fail clearly", () => {
  for (const result of [null, { status: 1 }, { status: null, signal: "SIGTERM" },
    { status: 0, error: { code: "ETIMEDOUT" } }]) {
    assert.throws(() => selectNativeTestPython(installedPython, { probe: () => result }), /native-test-python-probe-failed/);
  }
  assert.throws(() => selectNativeTestPython(installedPython, { probe: () => { throw Error("fixture probe failure"); } }), /native-test-python-probe-failed/);
});
