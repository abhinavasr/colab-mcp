// Colab Runner: a Batiyao AI plugin (https://developer.batiyao.com/ai-plugins).
// Runs Python on the person's own Google Colab computers through Google's hosted
// Colab MCP service. Plain ES2020 with no dependencies: this file is the bundle.

const VERSION = "1.0.0";
const TOKEN_URL = "https://oauth2.googleapis.com/token";
const COLAB_URL = "https://colaboratory.googleapis.com/mcp";
const SESSION = "batiyao"; // our own kernel, apart from the person's open notebooks

const WAIT_MS = 35000; // answer well inside the app's 60 seconds, finished or not
const PICTURE_WAIT_MS = 12000;
const MAX_CODE_BYTES = 20000;
const MAX_OUTPUT = 3000;
const MAX_RUNS = 10;
const MAX_STORE_BYTES = 56000; // the app allows 64 KB
const DONE = ["succeeded", "failed"];

const RUN_FIELDS = {
  run_id: { type: "string" },
  title: { type: "string", description: "The first line of the code." },
  status: { type: "string", enum: ["queued", "running", "succeeded", "failed"] },
  progress: { type: "integer", description: "0 until the code ends, then 100. Colab does not report a percentage." },
  message: { type: "string" },
};
const RUN_SCHEMA = {
  type: "object",
  properties: { ...RUN_FIELDS, output: { type: "string" } },
  required: ["run_id", "title", "status", "progress", "message", "output"],
};

const tools = [
  {
    name: "run_code",
    description:
      "Runs Python code on the person's Google Colab computer; may spend compute units. It starts a computer if none is on. The code can change or delete files there. Variables are kept for the next run. If the code takes long it returns a run_id at once; poll get_run_status with run_id.",
    inputSchema: {
      type: "object",
      properties: {
        code: { type: "string", description: "The complete Python code. Print the result. Charts made with matplotlib come back as pictures." },
        hardware: {
          type: "string",
          enum: ["any", "gpu"],
          description: "any = the computer that is already on, or an ordinary one. gpu = one with a graphics card, only if the person asked for a GPU.",
        },
      },
      required: ["code"],
    },
    outputSchema: RUN_SCHEMA,
    annotations: { readOnlyHint: false, destructiveHint: true, openWorldHint: true },
  },
  {
    name: "get_run_status",
    description: "Checks one run of Colab code and gives its output, with pictures. It does not start a new run.",
    inputSchema: {
      type: "object",
      properties: { run_id: { type: "string", description: "The run_id from run_code or list_runs." } },
      required: ["run_id"],
    },
    outputSchema: RUN_SCHEMA,
    annotations: { readOnlyHint: true, destructiveHint: false, openWorldHint: false },
  },
  {
    name: "list_runs",
    description: "Lists the last Colab runs started from this phone, newest first. It does not run anything.",
    inputSchema: { type: "object", properties: {} },
    outputSchema: {
      type: "object",
      properties: { runs: { type: "array", items: { type: "object", properties: RUN_FIELDS } } },
      required: ["runs"],
    },
    annotations: { readOnlyHint: true, destructiveHint: false, openWorldHint: false },
  },
  {
    name: "list_computers",
    description: "Lists the person's Google Colab computers that are on now. It does not start one.",
    inputSchema: { type: "object", properties: {} },
    outputSchema: {
      type: "object",
      properties: {
        computers: {
          type: "array",
          items: {
            type: "object",
            properties: { computer_id: { type: "string" }, title: { type: "string" }, status: { type: "string" } },
          },
        },
      },
      required: ["computers"],
    },
    annotations: { readOnlyHint: true, destructiveHint: false, openWorldHint: false },
  },
  {
    name: "stop_computer",
    description:
      "Turns off one Colab computer and deletes all its files and variables. Running code stops. This can't be undone. Saved notebooks in Google Drive stay.",
    inputSchema: {
      type: "object",
      properties: { computer_id: { type: "string", description: "The computer_id from list_computers." } },
      required: ["computer_id"],
    },
    outputSchema: {
      type: "object",
      properties: { computer_id: { type: "string" }, message: { type: "string" } },
      required: ["computer_id", "message"],
    },
    annotations: { readOnlyHint: false, destructiveHint: true, openWorldHint: false },
  },
];

/** An error whose message is written for the person. */
class Problem extends Error {}
/** The connection or Google gave up waiting: the same call may be repeated. */
class Unfinished extends Error {}

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const bytes = (s) => new TextEncoder().encode(s).length;

// ---- Google sign-in -------------------------------------------------------

let token = null; // { value, expires }: kept in memory only

function googleKey() {
  let key;
  try {
    key = JSON.parse(batiyao.plugin.config.google_key);
  } catch (e) {
    key = null;
  }
  if (!key || !key.client_id || !key.client_secret || !key.refresh_token) {
    throw new Problem("The Google key isn't complete. Make one with colab-mcp --make-plugin-key and paste the whole line into this plugin's settings.");
  }
  return key;
}

async function accessToken() {
  if (token && token.expires > Date.now()) return token.value;
  const key = googleKey();
  let response, body;
  try {
    response = await fetch(TOKEN_URL, {
      method: "POST",
      headers: { "Content-Type": "application/x-www-form-urlencoded" },
      body: new URLSearchParams({
        grant_type: "refresh_token",
        client_id: key.client_id,
        client_secret: key.client_secret,
        refresh_token: key.refresh_token,
      }).toString(),
    });
    body = await response.json();
  } catch (e) {
    throw new Unfinished("Couldn't reach Google");
  }
  if (body.access_token) {
    token = { value: body.access_token, expires: Date.now() + (Number(body.expires_in) || 3600) * 1000 - 60000 };
    return token.value;
  }
  if (response.status >= 500) throw new Unfinished("Google is busy");
  if (body.error === "invalid_grant") {
    throw new Problem("Google no longer accepts this key. Make a new one with colab-mcp --make-plugin-key and paste it into this plugin's settings.");
  }
  throw new Problem("Google refused the key. Check that the whole line was pasted into this plugin's settings.");
}

// ---- Google's Colab MCP service -------------------------------------------

let nextId = 1;

function readMessage(text, type, id) {
  if (!type.includes("text/event-stream")) return JSON.parse(text);
  for (const event of text.split(/\r?\n\r?\n/)) {
    const data = event.split(/\r?\n/).filter((l) => l.startsWith("data:")).map((l) => l.slice(5).trim()).join("\n");
    if (!data) continue;
    const message = JSON.parse(data);
    if (message.id === id && (message.result || message.error)) return message;
  }
  throw new Error("no answer in the stream");
}

function refusal(text) {
  if (/DEADLINE_EXCEEDED|UNAVAILABLE|deadline exceeded|currently unavailable/i.test(text)) return new Unfinished(text);
  if (/has not been used in project|SERVICE_DISABLED|is disabled/i.test(text)) {
    return new Problem("The Colab API isn't turned on for your Google Cloud project. Turn on colaboratory.googleapis.com there, wait a few minutes, then try again.");
  }
  if (/NOT_FOUND|not found/i.test(text)) return new Problem("That Colab computer is no longer on. Its files and variables are gone. Run the code again to start a new one.");
  if (/ABORTED/i.test(text)) return new Problem("Colab restarted while the code ran, often because it used too much memory. Its variables are gone.");
  if (/RESOURCE_EXHAUSTED/i.test(text)) return new Problem("Google's limit was reached and the code didn't run. Try again in a few minutes.");
  return new Problem("Colab refused this: " + (text.slice(0, 300) || "no reason given"));
}

async function colab(name, args, retry = true) {
  const bearer = await accessToken();
  const id = nextId++;
  let response, message;
  try {
    response = await fetch(COLAB_URL, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Accept: "application/json, text/event-stream",
        "MCP-Protocol-Version": "2025-06-18",
        Authorization: "Bearer " + bearer,
      },
      body: JSON.stringify({ jsonrpc: "2.0", id, method: "tools/call", params: { name, arguments: args } }),
    });
    if (response.status === 401 && retry) {
      token = null;
      return colab(name, args, false);
    }
    message = readMessage(await response.text(), response.headers.get("content-type") || "", id);
  } catch (e) {
    if (e instanceof Problem || e instanceof Unfinished) throw e;
    if (response && response.status === 429) throw refusal("RESOURCE_EXHAUSTED");
    if (response && response.status >= 400 && response.status < 500) throw refusal("HTTP " + response.status);
    throw new Unfinished("Lost the connection to Colab");
  }
  if (message.error) throw refusal(String(message.error.message || ""));
  const result = message.result || {};
  const text = (result.content || []).map((c) => c.text || "").join("\n");
  if (result.isError) throw refusal(text);
  if (result.structuredContent) return result.structuredContent;
  try {
    return JSON.parse(text || "{}");
  } catch (e) {
    throw new Problem("Colab answered in a form this plugin can't read. Look for a newer version of it.");
  }
}

// ---- Saved runs -----------------------------------------------------------
// The app may start the plugin afresh before any call, so runs are stored.

let runs = null;
let saving = Promise.resolve();

async function loadRuns() {
  if (!runs) {
    let saved = [];
    try {
      saved = JSON.parse((await batiyao.plugin.storage.get("runs")) || "[]");
    } catch (e) {
      saved = [];
    }
    if (!runs) runs = saved;
  }
  return runs;
}

function saveRuns() {
  while (runs.length > MAX_RUNS || (runs.length > 1 && bytes(JSON.stringify(runs)) > MAX_STORE_BYTES)) {
    const oldDone = runs.findIndex((r) => DONE.includes(r.status));
    runs.splice(oldDone === -1 ? 0 : oldDone, 1);
  }
  const text = JSON.stringify(runs);
  saving = saving.catch(() => {}).then(() => batiyao.plugin.storage.set("runs", text));
  return saving;
}

// ---- Running code ---------------------------------------------------------

// Defined once in our kernel. begin() makes sure that a repeated request can
// never run the same code twice, and pictures shown by the code are kept.
const PRELUDE = `
if "_batiyao" not in globals():
    class _Batiyao:
        def __init__(self):
            self.begun, self.pictures, self.current = set(), {}, None
            get_ipython().display_pub.register_hook(self.keep)
        def begin(self, run_id):
            if run_id in self.begun:
                raise RuntimeError("batiyao-already-ran")
            self.begun.add(run_id)
            self.current = run_id
            self.pictures[run_id] = []
            for old in list(self.pictures)[:-5]:
                del self.pictures[old]
        def keep(self, message):
            data = message.get("content", {}).get("data", {})
            kept = self.pictures.get(self.current)
            for mime in ("image/png", "image/jpeg"):
                if kept is not None and mime in data:
                    size = sum(len(p[1]) for p in kept) + len(data[mime])
                    if len(kept) < 3 and size < 900000:
                        kept.append([mime, data[mime]])
                    break
            return message
        def send(self, run_id):
            import json
            print(json.dumps(self.pictures.get(run_id, [])))
    _batiyao = _Batiyao()
`;

const HARDWARE = { VARIANT_CPU: "Ordinary computer", VARIANT_GPU: "GPU computer", VARIANT_TPU: "TPU computer" };

async function findComputer(run) {
  const list = (await colab("list_runtimes", {})).runtimes || [];
  const wanted = list.find((r) => run.hardware !== "gpu" || (r.runtimeSpec || {}).variant === "VARIANT_GPU");
  if (wanted) return wanted.name;

  const specs = ((await colab("list_runtime_specs", {})).runtimeSpecs || [])
    .filter((s) => s.eligible && s.key.variant === (run.hardware === "gpu" ? "VARIANT_GPU" : "VARIANT_CPU"))
    .map((s) => s.key);
  // The plainest one spends the fewest compute units.
  const spec =
    specs.find((k) => k.shape !== "SHAPE_HIGHMEM" && ["T4", "NONE"].includes(k.accelerator)) ||
    specs.find((k) => k.shape !== "SHAPE_HIGHMEM") ||
    specs[0];
  if (!spec) {
    throw new Problem(
      run.hardware === "gpu"
        ? "Your Colab account can't use a GPU right now. Run it without one, or try again later."
        : "Your Colab account can't start a computer right now. Try again later."
    );
  }
  run.message = "Starting a Colab computer";
  const made = await colab("create_runtime", { runtime: { runtimeSpec: spec }, requestId: run.request_id });
  return made.name;
}

const clip = (s) => (s.length <= MAX_OUTPUT ? s : `[Shortened: the last ${MAX_OUTPUT} characters]\n` + s.slice(-MAX_OUTPUT));

async function work(run) {
  if (!run.computer) {
    run.computer = await findComputer(run);
    await saveRuns();
  }
  const session = `${run.computer}/sessions/${SESSION}`;
  if (!run.sent) {
    const ready = await colab("execute_code", { session, code: PRELUDE });
    if (ready.executionError) throw new Problem("Colab couldn't get ready to run the code. Try again.");
    run.sent = true;
    run.status = "running";
    run.message = "Running";
    await saveRuns(); // before sending, so a restart asks for this run and not a new one
  }
  const answer = await colab("execute_code", {
    session,
    executionId: run.execution_id,
    code: `_batiyao.begin("${run.run_id}")\n${run.code}`,
  });
  const error = answer.executionError;
  if (error && error.value === "batiyao-already-ran") {
    throw new Problem("The code ran, but its output was lost when the connection dropped. Files and variables it made are still there.");
  }
  run.output = clip([answer.stdout, answer.result, answer.stderr].filter(Boolean).map((s) => s.trimEnd()).join("\n"));
  run.status = error ? "failed" : "succeeded";
  run.message = error ? clip(`The code stopped with ${error.name}: ${error.value}`) : "Finished";
}

const active = new Map(); // run_id -> the promise driving it

function drive(run) {
  if (!active.has(run.run_id)) {
    const promise = (async () => {
      for (let tries = 0; !DONE.includes(run.status); tries++) {
        try {
          await work(run);
        } catch (e) {
          if (e instanceof Unfinished) {
            if (tries >= 3) return; // stays unfinished: the next status call goes on
            await sleep(2000 * (tries + 1));
            continue;
          }
          run.status = "failed";
          run.message = e instanceof Problem ? e.message : "Something went wrong in this plugin. Try again.";
          if (!(e instanceof Problem)) console.error(e);
        }
      }
      delete run.code;
      await saveRuns();
    })().finally(() => active.delete(run.run_id));
    active.set(run.run_id, promise);
  }
  return active.get(run.run_id);
}

async function pictures(run) {
  if (run.status !== "succeeded") return [];
  const asked = colab("execute_code", {
    session: `${run.computer}/sessions/${SESSION}`,
    code: `_batiyao.send("${run.run_id}")`,
  })
    .then((answer) => JSON.parse(answer.stdout))
    .catch(() => []);
  // Another run may be using the kernel: give the words now rather than wait.
  const kept = await Promise.race([asked, sleep(PICTURE_WAIT_MS).then(() => [])]);
  return kept.map(([mimeType, data]) => ({ type: "image", mimeType, data: data.replace(/\s/g, "") }));
}

const view = (run) => ({
  run_id: run.run_id,
  title: run.title,
  status: run.status,
  progress: DONE.includes(run.status) ? 100 : 0,
  message: run.message,
});

async function report(run) {
  await Promise.race([drive(run), sleep(WAIT_MS)]);
  const structuredContent = { ...view(run), output: run.output || "" };
  return {
    content: [{ type: "text", text: JSON.stringify(structuredContent) }, ...(await pictures(run))],
    structuredContent,
  };
}

// ---- The tools ------------------------------------------------------------

const answer = (structuredContent) => ({
  content: [{ type: "text", text: JSON.stringify(structuredContent) }],
  structuredContent,
});

const handlers = {
  async run_code(args) {
    const code = typeof args.code === "string" ? args.code.trim() : "";
    if (!code) throw new Problem("There is no code to run. Send the complete Python in code.");
    if (bytes(code) > MAX_CODE_BYTES) throw new Problem("The code is too long. Send at most 20,000 characters.");
    if (/^%%|^\s*from\s+__future__/m.test(code)) {
      throw new Problem("Lines starting with %% and __future__ imports don't work here. Send plain Python without them.");
    }
    if (args.hardware !== undefined && !["any", "gpu"].includes(args.hardware)) {
      throw new Problem("hardware must be any or gpu. Leave it out for an ordinary computer.");
    }
    googleKey();
    await loadRuns();
    const run = {
      run_id: "run_" + crypto.randomUUID().slice(0, 8),
      request_id: crypto.randomUUID(),
      execution_id: crypto.randomUUID(),
      title: code.split("\n")[0].slice(0, 80),
      hardware: args.hardware || "any",
      status: "queued",
      message: "Getting a Colab computer ready",
      code,
    };
    runs.push(run);
    await saveRuns();
    return report(run);
  },

  async get_run_status(args) {
    const run = (await loadRuns()).find((r) => r.run_id === args.run_id);
    if (!run) throw new Problem("No run has that run_id. Use a run_id from run_code or list_runs.");
    return report(run);
  },

  async list_runs() {
    return answer({ runs: (await loadRuns()).map(view).reverse() });
  },

  async list_computers() {
    const list = (await colab("list_runtimes", {})).runtimes || [];
    return answer({
      computers: list.map((r) => {
        const spec = r.runtimeSpec || {};
        const chip = spec.accelerator && spec.accelerator !== "NONE" ? ` (${spec.accelerator})` : "";
        return { computer_id: r.name, title: (HARDWARE[spec.variant] || "Computer") + chip, status: "on" };
      }),
    });
  },

  async stop_computer(args) {
    const list = (await colab("list_runtimes", {})).runtimes || [];
    if (!list.some((r) => r.name === args.computer_id)) {
      throw new Problem("No computer that is on has that computer_id. Use one from list_computers.");
    }
    await colab("delete_runtime", { name: args.computer_id });
    return answer({ computer_id: args.computer_id, message: "Turned off. Everything on it was deleted." });
  },
};

async function callTool(params) {
  try {
    return await handlers[params.name](params.arguments || {});
  } catch (e) {
    let message = "Something went wrong in this plugin. Try again.";
    if (e instanceof Problem) message = e.message;
    else if (e instanceof Unfinished) message = "Colab didn't answer. Check the connection and try again.";
    else console.error(e);
    return { content: [{ type: "text", text: message }], isError: true };
  }
}

batiyao.plugin.serve(async (message) => {
  const { id, method, params } = message;
  if (id === undefined) return null;
  const ok = (result) => ({ jsonrpc: "2.0", id, result });
  switch (method) {
    case "initialize":
      return ok({
        protocolVersion: (params && params.protocolVersion) || "2025-06-18",
        capabilities: { tools: {} },
        serverInfo: { name: "colab-runner", version: VERSION },
      });
    case "ping":
      return ok({});
    case "tools/list":
      return ok({ tools });
    case "tools/call":
      if (params && Object.prototype.hasOwnProperty.call(handlers, params.name)) return ok(await callTool(params));
      return { jsonrpc: "2.0", id, error: { code: -32602, message: "Unknown tool: " + (params && params.name) } };
    default:
      return { jsonrpc: "2.0", id, error: { code: -32601, message: "Method not found: " + method } };
  }
});
