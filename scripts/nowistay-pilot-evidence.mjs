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

// Wrap the returned body before SDK JSON/SSE consumers can materialize it.
export function boundedMcpFetch(fetchFn, limit = 1048576) {
  if (typeof fetchFn !== "function" || !Number.isSafeInteger(limit) || limit < 1 || limit > 1048576)
    throw new Error("pilot-transport-boundary-unavailable");
  return async (...args) => {
    const response = await fetchFn(...args);
    const declared = response.headers?.get("content-length");
    if (declared && /^\d+$/.test(declared) && Number(declared) > limit) {
      await response.body?.cancel().catch(() => undefined);
      throw new Error("pilot-read-response-too-large");
    }
    if (!response.body) return response;
    const reader = response.body.getReader();
    let consumed = 0;
    const stream = new ReadableStream({
      async pull(controller) {
        try {
          const next = await reader.read();
          if (next.done) { controller.close(); return; }
          consumed += next.value.byteLength;
          if (consumed > limit) {
            controller.error(new Error("pilot-read-response-too-large"));
            await reader.cancel().catch(() => undefined);
            return;
          }
          controller.enqueue(next.value);
        } catch (error) {
          const code = error?.message === "pilot-read-response-too-large" ?
            "pilot-read-response-too-large" : "pilot-read-transport-failed";
          controller.error(new Error(code));
          await reader.cancel().catch(() => undefined);
        }
      },
      async cancel(reason) { await reader.cancel(reason).catch(() => undefined); }
    }, { highWaterMark: 0 });
    return new Response(stream, { status: response.status, statusText: response.statusText,
                                  headers: response.headers });
  };
}

export function capPilotTransport(transport) {
  // Cover native OAuth/cleanup and the actual SDK parser boundary independently.
  // Never rely on a compatible-looking wrapper's delegation remaining unchanged.
  let slots;
  if (transport && typeof transport.cleanupFetch === "function" &&
      transport.transport && typeof transport.transport._fetch === "function") {
    slots = [[transport, "cleanupFetch"], [transport.transport, "_fetch"]];
  } else if (transport && typeof transport._fetch === "function") {
    slots = [[transport, "_fetch"]];
  } else {
    throw new Error("pilot-transport-boundary-unavailable");
  }
  for (const [owner, slot] of slots) {
    const capped = boundedMcpFetch(owner[slot].bind(owner));
    owner[slot] = capped;
    if (owner[slot] !== capped) throw new Error("pilot-transport-boundary-unavailable");
  }
  return transport;
}
