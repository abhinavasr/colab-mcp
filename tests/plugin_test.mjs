// Run with: node --test tests/plugin_test.mjs
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";

const read = (path) => readFileSync(new URL(`../${path}`, import.meta.url), "utf8");
const source = read("plugin/plugin.js");
const manifest = JSON.parse(read("batiyao-plugin.json"));
const KEY = JSON.stringify({ client_id: "id", client_secret: "secret", refresh_token: "refresh" });
const CPU = { variant: "VARIANT_CPU", accelerator: "NONE", shape: "SHAPE_STANDARD" };
const GPU = { variant: "VARIANT_GPU", accelerator: "T4", shape: "SHAPE_STANDARD" };

const json = (body, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

/** Google's side: enough of it to answer, and a record of what was asked. */
class Google {
  constructor() {
    this.runtimes = [];
    this.calls = [];
    this.execute = () => ({ stdout: "42\n" });
  }
  names() {
    return this.calls.map((c) => c.name);
  }
  sent() {
    return this.calls.filter((c) => c.arguments.executionId);
  }
  fetch = async (url, init) => {
    if (url === "https://oauth2.googleapis.com/token") {
      if (this.badKey) return json({ error: "invalid_grant" }, 400);
      return json({ access_token: "token", expires_in: 3600 });
    }
    assert.equal(url, "https://colaboratory.googleapis.com/mcp");
    assert.equal(init.headers.Authorization, "Bearer token");
    const { id, params } = JSON.parse(init.body);
    this.calls.push(params);
    const result = await this.answer(params.name, params.arguments);
    return json({
      jsonrpc: "2.0",
      id,
      result: typeof result === "string"
        ? { isError: true, content: [{ type: "text", text: result }] }
        : { structuredContent: result },
    });
  };
  answer(name, args) {
    if (name === "list_runtimes") return { runtimes: this.runtimes };
    if (name === "list_runtime_specs") {
      return { runtimeSpecs: [{ key: GPU, eligible: !this.noGpu }, { key: CPU, eligible: true }] };
    }
    if (name === "create_runtime") {
      const made = { name: "runtimes/new", runtimeSpec: args.runtime.runtimeSpec };
      this.runtimes.push(made);
      return made;
    }
    if (name === "delete_runtime") return {};
    assert.equal(name, "execute_code");
    if (args.executionId) return this.execute(args);
    return args.code.includes("_batiyao.send(") ? { stdout: this.pictures || "[]" } : {};
  }
}

/** Starts the plugin as the app does. Timers run 100 times faster. */
function start(google, store = new Map(), google_key = KEY) {
  let serve;
  vm.runInNewContext(source, {
    batiyao: {
      plugin: {
        serve: (f) => (serve = f),
        config: { google_key },
        storage: { get: async (k) => store.get(k), set: async (k, v) => void store.set(k, v) },
      },
    },
    fetch: google.fetch,
    setTimeout: (f, ms) => setTimeout(f, ms / 100),
    crypto,
    console,
    TextEncoder,
    URLSearchParams,
  });
  return async (name, args = {}) => {
    const { result } = await serve({ jsonrpc: "2.0", id: 1, method: "tools/call", params: { name, arguments: args } });
    return JSON.parse(JSON.stringify(result));
  };
}

test("the manifest lists the tools exactly as the plugin serves them", async () => {
  let serve;
  vm.runInNewContext(source, { batiyao: { plugin: { serve: (f) => (serve = f) } } });
  const { result } = await serve({ jsonrpc: "2.0", id: 1, method: "tools/list" });
  assert.deepEqual(JSON.parse(JSON.stringify(result.tools)), manifest.tools);
  for (const tool of manifest.tools) assert.ok(tool.description.split(". ")[0].length <= 90, tool.name);
  const { result: init } = await serve({ jsonrpc: "2.0", id: 2, method: "initialize", params: {} });
  assert.equal(init.serverInfo.version, manifest.version);
  assert.equal(init.serverInfo.name, manifest.name);
});

test("starts a computer when none is on, and reuses it", async () => {
  const google = new Google();
  const call = start(google);
  const first = (await call("run_code", { code: "print(42)" })).structuredContent;
  assert.deepEqual([first.status, first.progress, first.output], ["succeeded", 100, "42"]);
  await call("run_code", { code: "print(43)" });
  assert.equal(google.names().filter((n) => n === "create_runtime").length, 1);
  assert.deepEqual(google.calls.find((c) => c.name === "create_runtime").arguments.runtime.runtimeSpec, CPU);
  assert.equal(google.sent()[0].arguments.session, "runtimes/new/sessions/batiyao");
  assert.deepEqual((await call("list_runs")).structuredContent.runs.map((r) => r.title), ["print(43)", "print(42)"]);
});

test("a GPU run does not settle for an ordinary computer", async () => {
  const google = new Google();
  google.runtimes = [{ name: "runtimes/cpu", runtimeSpec: CPU }];
  const call = start(google);
  await call("run_code", { code: "x", hardware: "gpu" });
  assert.equal(google.sent()[0].arguments.session, "runtimes/new/sessions/batiyao");
  google.runtimes = [];
  google.noGpu = true;
  const refused = (await call("run_code", { code: "x", hardware: "gpu" })).structuredContent;
  assert.match(refused.message, /can't use a GPU/);
});

test("errors in the code and pictures come back", async () => {
  const google = new Google();
  const call = start(google);
  google.execute = () => ({ executionError: { name: "NameError", value: "no x" } });
  const failed = (await call("run_code", { code: "x" })).structuredContent;
  assert.deepEqual([failed.status, failed.message], ["failed", "The code stopped with NameError: no x"]);
  google.execute = () => ({});
  google.pictures = '[["image/png", "aGk=\\n"]]';
  const drawn = await call("run_code", { code: "plot()" });
  assert.deepEqual(drawn.content[1], { type: "image", mimeType: "image/png", data: "aGk=" });
});

test("a long run returns at once and is asked for again after a restart", async () => {
  const google = new Google();
  const store = new Map();
  google.execute = () => new Promise(() => {});
  const started = (await start(google, store)("run_code", { code: "train()" })).structuredContent;
  assert.deepEqual([started.status, started.progress], ["running", 0]);

  google.execute = () => ({ stdout: "done" });
  const again = start(google, store);
  const done = (await again("get_run_status", { run_id: started.run_id })).structuredContent;
  assert.deepEqual([done.status, done.output], ["succeeded", "done"]);
  const [a, b] = google.sent();
  assert.deepEqual(a, b); // the identical call, which Google reattaches to
  assert.ok(!store.get("runs").includes('"code"'));
  await again("get_run_status", { run_id: started.run_id });
  assert.equal(google.sent().length, 2); // a finished run is never sent again
});

test("a timeout repeats the identical call, a refusal does not", async () => {
  const google = new Google();
  const call = start(google);
  let count = 0;
  google.execute = () => (++count === 1 ? "DEADLINE_EXCEEDED: still running" : { stdout: "ok" });
  assert.equal((await call("run_code", { code: "x" })).structuredContent.output, "ok");
  assert.deepEqual(google.sent()[0], google.sent()[1]);
  google.execute = () => "NOT_FOUND: no runtime";
  assert.match((await call("run_code", { code: "x" })).structuredContent.message, /no longer on/);
  assert.equal(google.sent().length, 3);
});

test("says what to change", async () => {
  const google = new Google();
  const refused = async (call, name, args, pattern) => {
    const result = await call(name, args);
    assert.equal(result.isError, true);
    assert.match(result.content[0].text, pattern);
  };
  await refused(start(google, new Map(), "nonsense"), "run_code", { code: "x" }, /--make-plugin-key/);
  await refused(start(google), "run_code", { code: "%%bash\nls" }, /plain Python/);
  await refused(start(google), "get_run_status", { run_id: "run_no" }, /list_runs/);
  await refused(start(google), "stop_computer", { computer_id: "runtimes/no" }, /list_computers/);
  assert.ok(!google.names().includes("delete_runtime"));
  google.badKey = true;
  await refused(start(google), "list_computers", {}, /no longer accepts/);
});

test("the saved runs stay inside the app's 64 KB", async () => {
  const google = new Google();
  const store = new Map();
  const call = start(google, store);
  google.execute = () => ({ stdout: "é".repeat(9000) });
  for (let i = 0; i < 14; i++) await call("run_code", { code: "#" + "é".repeat(9000) });
  assert.ok(Buffer.byteLength(store.get("runs")) < 64 * 1024);
  assert.ok((await call("list_runs")).structuredContent.runs.length <= 10);
});
