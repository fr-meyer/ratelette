/** Test-only explicit interpreter selection; no production configuration hook. */
import { spawnSync } from "node:child_process";
import { accessSync, constants, realpathSync, statSync } from "node:fs";
import { isAbsolute } from "node:path";

export const TEST_PYTHON_VARIABLE = "RATELETTE_NATIVE_REST_TEST_PYTHON";
const failed = code => new Error(`native-test-python-${code}: select an existing absolute Python >=3.10 with ${TEST_PYTHON_VARIABLE}`);

export function selectNativeTestPython(selection, { probe = spawnSync } = {}) {
  if (selection === undefined || selection === "") throw failed("missing-selection");
  if (typeof selection !== "string" || !isAbsolute(selection)) throw failed("invalid-path");
  let python;
  try {
    python = realpathSync(selection);
    if (!statSync(python).isFile()) throw failed("invalid-path");
    accessSync(python, constants.X_OK);
  } catch { throw failed("invalid-path"); }
  let result;
  try {
    result = probe(python, ["-I", "-S", "-B", "-c",
      "import json,sys;print(json.dumps(list(sys.version_info[:3])))"], {
      env: { PATH: "/usr/bin:/bin" }, shell: false, timeout: 3000,
      maxBuffer: 4096, encoding: "utf8", stdio: ["ignore", "pipe", "pipe"],
    });
  } catch { throw failed("probe-failed"); }
  if (!result || result.error || result.signal || result.status !== 0) throw failed("probe-failed");
  let version;
  try { version = JSON.parse(result.stdout); }
  catch { throw failed("invalid-version"); }
  if (!Array.isArray(version) || version.length !== 3 ||
      version.some(number => !Number.isSafeInteger(number) || number < 0) ||
      !(version[0] > 3 || (version[0] === 3 && version[1] >= 10))) throw failed("invalid-version");
  return python;
}
