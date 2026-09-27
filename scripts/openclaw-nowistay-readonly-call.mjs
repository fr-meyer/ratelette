#!/usr/bin/env node

import { readdir, writeFile } from "node:fs/promises";
import path from "node:path";
import { pathToFileURL } from "node:url";
import { createRequire } from "node:module";
import { validatePilotRead, pilotReadEnvelope, capPilotTransport } from "./nowistay-pilot-evidence.mjs";

const READ_TOOLS = new Set([
  "list_properties",
  "get_property",
  "get_calendar_ari",
  "list_bookings",
  "get_booking",
  "get_welcome_book",
  "list_welcome_book_pages",
  "get_welcome_book_page",
  "list_property_knowledge_questions",
  "get_property_knowledge_question",
  "list_threads",
  "get_thread_messages",
]);

function usage() {
  console.error("Usage: node scripts/openclaw-nowistay-readonly-call.mjs <catalog|tool|pilot-evidence> [toolName] [jsonArgs] [outputPath]");
  process.exit(2);
}

async function importMatching(directory, patterns, requiredExportGroups = []) {
  let entries;
  try {
    entries = (await readdir(directory)).sort();
  } catch {
    return null;
  }
  for (const pattern of patterns) {
    for (const match of entries.filter((entry) => pattern.test(entry))) {
      const loaded = await import(pathToFileURL(path.join(directory, match)).href);
      const hasRequiredExports = requiredExportGroups.every((names) =>
        names.some((name) => typeof loaded[name] === "function"),
      );
      if (hasRequiredExports) {
        return loaded;
      }
    }
  }
  return null;
}

async function loadOpenClawMcpRuntime() {
  const runtimeExports = [["createSessionMcpRuntime", "n"]];
  const configExports = [["listConfiguredMcpServers", "t"]];
  const runtimeModule =
    (await importMatching(
      "/app/dist/agents",
      [/^agent-bundle-mcp-runtime\.js$/],
      runtimeExports,
    )) ??
    (await importMatching(
      "/app/dist",
      [/^agent-bundle-mcp-runtime(?!-(?:config|shared)(?:-|\.)).*\.(?:js|mjs)$/],
      runtimeExports,
    )) ??
    (await importMatching(
      "/app/node_modules/openclaw/dist/agents",
      [/^agent-bundle-mcp-runtime.*\.(?:js|mjs)$/],
      runtimeExports,
    ));
  const configModule =
    (await importMatching(
      "/app/dist",
      [/^mcp-config-(?!mutation|normalize).*\.(?:js|mjs)$/, /^mcp-config\.(?:js|mjs)$/],
      configExports,
    )) ??
    (await importMatching(
      "/app/node_modules/openclaw/dist",
      [/^mcp-config-(?!mutation|normalize).*\.(?:js|mjs)$/, /^mcp-config\.(?:js|mjs)$/],
      configExports,
    ));

  const createSessionMcpRuntime = runtimeModule?.createSessionMcpRuntime ?? runtimeModule?.n;
  const listConfiguredMcpServers = configModule?.listConfiguredMcpServers ?? configModule?.t;
  if (!createSessionMcpRuntime || !listConfiguredMcpServers) {
    throw new Error("could not load OpenClaw MCP runtime helpers");
  }
  return { createSessionMcpRuntime, listConfiguredMcpServers };
}

async function createBoundedPilotRuntime(loaded, serverName) {
  const transportModule =
    await importMatching("/app/dist",
      [/^mcp-transport-(?!config|shared).*\.(?:js|mjs)$/],
      [["resolveMcpTransport", "t"], ["createMcpJsonSchemaValidator", "a"]]) ??
    await importMatching("/app/dist/agents", [/^mcp-transport\.js$/],
      [["resolveMcpTransport"], ["createMcpJsonSchemaValidator"]]);
  const resolveTransport = transportModule?.resolveMcpTransport ?? transportModule?.t;
  const validator = transportModule?.createMcpJsonSchemaValidator ?? transportModule?.a;
  if (typeof resolveTransport !== "function" || typeof validator !== "function")
    throw new Error("pilot-transport-boundary-unavailable");
  let Client;
  for (const root of ["/app/package.json", "/app/node_modules/openclaw/package.json"]) {
    try {
      const sdk = await import(pathToFileURL(createRequire(root).resolve(
        "@modelcontextprotocol/sdk/client/index.js")).href);
      Client = sdk.Client ?? sdk.default?.Client;
      if (typeof Client === "function") break;
    } catch {}
  }
  if (typeof Client !== "function") throw new Error("pilot-transport-boundary-unavailable");
  const resolved = await resolveTransport(serverName, loaded.mcpServers[serverName], { cfg: loaded.config });
  if (!resolved || resolved.transportType !== "streamable-http")
    throw new Error("pilot-transport-boundary-unavailable");
  const transport = capPilotTransport(resolved.transport);
  const client = new Client({ name: "ratelette-pilot-readonly", version: "0.1" },
    { capabilities: {}, jsonSchemaValidator: validator() });
  try {
    await client.connect(transport, { timeout: 30000 });
  } catch {
    await client.close().catch(() => undefined);
    throw new Error("pilot-read-connection-failed");
  }
  return {
    async callTool(server, tool, args) {
      validatePilotRead(server, loaded.mcpServers[server], tool, args);
      return await client.callTool({ name: tool, arguments: args }, undefined, { timeout: 60000 });
    },
    async dispose() { await client.close(); }
  };
}

const mode = process.argv[2];
if (!mode) {
  usage();
}

const { createSessionMcpRuntime, listConfiguredMcpServers } = await loadOpenClawMcpRuntime();
const loaded = await listConfiguredMcpServers();
if (!loaded.ok) {
  console.error(loaded.error);
  process.exit(1);
}
const serverName = process.env.RATELETTE_NOWISTAY_MCP_SERVER?.trim() || "nowistay";
if (!loaded.mcpServers[serverName]) {
  console.error(`No configured MCP server named "${serverName}" in ${loaded.path}`);
  process.exit(1);
}

const pilotMode = mode === "pilot-evidence";
let pilotProvenance;
if (pilotMode) {
  if (!process.argv[5]) { console.error("pilot-read-output-required"); process.exit(2); }
  try {
    pilotProvenance = validatePilotRead(serverName, loaded.mcpServers[serverName],
      process.argv[3], JSON.parse(process.argv[4] || "{}"));
  } catch {
    console.error("pilot-read-scope-invalid");
    process.exit(2);
  }
}

const runtime = pilotMode ? await createBoundedPilotRuntime(loaded, serverName) : createSessionMcpRuntime({
  sessionId: `ratelette-nowistay-readonly-${Date.now()}`,
  workspaceDir: process.cwd(),
  cfg: {
    ...loaded.config,
    mcp: {
      ...loaded.config.mcp,
      servers: { [serverName]: loaded.mcpServers[serverName] },
    },
  },
  manifestRegistry: { plugins: [] },
});

try {
  let result;
  if (mode === "catalog") {
    result = await runtime.getCatalog();
  } else if (mode === "tool" || pilotMode) {
    const toolName = process.argv[3];
    if (!READ_TOOLS.has(toolName)) {
      console.error(`Refusing non-read or unknown tool: ${toolName}`);
      process.exit(2);
    }
    const args = process.argv[4] ? JSON.parse(process.argv[4]) : {};
    const startedAt = new Date().toISOString();
    result = await runtime.callTool(serverName, toolName, args);
    if (pilotMode) {
      result = pilotReadEnvelope(pilotProvenance, result, startedAt, new Date().toISOString());
    }
  } else {
    usage();
  }

  const serialized = `${JSON.stringify(result, null, 2)}\n`;
  if (pilotMode && Buffer.byteLength(serialized, "utf8") > 1048576) {
    console.error("pilot-read-response-too-large");
    process.exit(1);
  }
  const outputPath = mode === "catalog" ? process.argv[3] : process.argv[5];
  if (outputPath) {
    await writeFile(outputPath, serialized, { mode: 0o600, ...(pilotMode ? { flag: "wx" } : {}) });
  } else {
    process.stdout.write(serialized);
  }
} finally {
  await runtime.dispose?.();
  await runtime.joinCleanup?.();
}
