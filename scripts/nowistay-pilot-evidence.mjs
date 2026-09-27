// Pure validation/receipt helpers; no network or OpenClaw dependencies.
const SERVER = "ratelette-nowistay-readonly";
const ENDPOINT = "https://api.nowistay.com/mcp";
const ALLOWED_TOOLS = new Set(["list_properties", "get_property", "get_calendar_ari"]);

export function validatePilotRead(serverName, config, tool, args) {
  const fail = () => { throw new Error("pilot-read-scope-invalid"); };
  if (serverName !== SERVER || !config || config.url !== ENDPOINT ||
      config.transport !== "streamable-http" || tool !== "get_calendar_ari") fail();
  const tools = config.toolFilter?.include;
  if (!Array.isArray(tools) || !tools.includes(tool) ||
      tools.some((name) => !ALLOWED_TOOLS.has(name))) fail();
  if (!args || Array.isArray(args) || typeof args !== "object" ||
      Object.keys(args).sort().join(",") !== "end_date,property_id,start_date" ||
      !Number.isSafeInteger(args.property_id) || args.property_id < 1 ||
      args.property_id > 1000000000 || typeof args.start_date !== "string" ||
      !/^\d{4}-\d{2}-\d{2}$/.test(args.start_date) || args.start_date.startsWith("0000-") ||
      args.end_date !== args.start_date) fail();
  const date = new Date(args.start_date + "T00:00:00Z");
  if (!Number.isFinite(date.getTime()) || date.toISOString().slice(0, 10) !== args.start_date) fail();
  return { provider: "nowistay", endpoint: ENDPOINT, server: SERVER, tool,
    params: { ...args }, mode: "read-only", writes_enabled: false,
    origin_policy: "pinned-mcp-configuration" };
}

export function pilotReadEnvelope(provenance, response, startedAt, completedAt) {
  const start = new Date(startedAt), end = new Date(completedAt);
  if (!Number.isFinite(start.getTime()) || !Number.isFinite(end.getTime()) || end < start)
    throw new Error("pilot-read-clock-invalid");
  return { schema_version: "ratelette.nowistay.pilot_read/v1",
    provenance: { ...provenance, started_at: startedAt, completed_at: completedAt }, response };
}
