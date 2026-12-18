// Run with node --experimental-vm-modules --test tests/*.mjs. No packages or network required.
import test from "node:test";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { SourceTextModule, SyntheticModule } from "node:vm";

const source = await readFile(new URL("../desktop/plugin.js", import.meta.url), "utf8");
const plugin = new SourceTextModule(source);
await plugin.link((name) => {
  const exports = name === "react" ? ["createElement", "useEffect", "useState"] : ["host"];
  return new SyntheticModule(exports, function () {
    for (const key of exports) this.setExport(key, () => {});
  });
});
await plugin.evaluate();
const { keeper, inventory, compare, dueAt } = plugin.namespace;
const response = (...models) => ({
  providers: [{ slug: "example", models, api_url: "private", usage: { accounts: ["private"] } }],
});
const local = { mode: "local", connectionId: "source", profile: "a", targetProfile: "a" };
const remote = { ...local, mode: "remote", connectionId: "elsewhere" };
const key = (r) => JSON.stringify([r.connectionId, r.profile, r.targetProfile]);
function fixture(request, routes = [local, remote]) {
  const store = new Map(),
    calls = [];
  const storage = {
    get: (k, d) => store.get(k) ?? d,
    set: (k, v) => store.set(k, structuredClone(v)),
    remove: (k) => store.delete(k),
  };
  const app = keeper(
    { storage },
    {
      profileRoutes: async () => routes,
      requestProfile: async (r, name, p) => {
        calls.push([r, name, p]);
        return request(r, p);
      },
    },
  );
  return { app, calls, store };
}
test("only unique IDs survive, not account details or unauthenticated providers", () => {
  const data = response("a", "a", "", null, "b");
  data.providers.push({ slug: "other", models: ["c"], authenticated: false });
  assert.deepEqual(inventory(data), [{ slug: "example", ids: ["a", "b"] }]);
  assert.throws(() => inventory(response()));
});
test("drops preserve the comparison list, additions and recovery are detected", () => {
  const a = compare(null, inventory(response("one", "two")), 1);
  const b = compare(a, inventory(response("one", "three")), 2);
  assert.deepEqual(b.missing, ["example / two"]);
  assert.deepEqual(b.added, ["example / three"]);
  assert.equal(b.accepted, 1);
  const c = compare(b, inventory(response("one", "two", "three")), 3);
  assert.deepEqual(c.missing, []);
  assert.equal(c.accepted, 3);
});
test("normal cadence and capped retry backoff", () => {
  assert.equal(dueAt({}, 45), 0);
  assert.deepEqual(
    [0, 1, 2, 3, 4, 8].map((f) => (dueAt({ attempted: 1000, failures: f }, 45) - 1000) / 60000),
    [45, 10, 20, 40, 45, 45],
  );
});
test("explicit force preflights; scheduled and normal checks never reset a cache", async () => {
  const {app, calls} = fixture(() => response("one"));
  await app.run(key(local), true);
  await app.run(key(local));
  assert.deepEqual(calls.map(x=>x[2].refresh), [false,true,false]);
  app.stop();
});
test("manual check does not reset or schedule a second pass without opt-in", async () => {
  const { app, calls } = fixture(() => response("one"));
  await app.run();
  assert.equal(calls.length, 0);
  await app.run(key(local));
  await app.run();
  assert.deepEqual(
    calls.map((x) => x[2].refresh),
    [false],
  );
  assert.ok(calls.every(([r, n, p]) => r === local && n === "model.options" && p.explicit_only));
  assert.equal(app.selected().size, 0);
  app.stop();
});
test("two sources with equal names are isolated and remote routes cannot be forced", async () => {
  const other = { ...local, connectionId: "b" };
  const { app, calls } = fixture((r) => response(r.connectionId), [local, other, remote]);
  await app.run(key(remote));
  assert.equal(calls.length, 0);
  app.configure({ enabled: [local, other, remote].map(key) });
  try {
    await app.run();
    await app.run();
    assert.equal(calls.length, 2);
    assert.ok(calls.every(([, , params]) => params.refresh === false));
    assert.deepEqual(app.read(key(other)).current[0].ids, ["b"]);
    assert.equal(app.view().routes.length, 2);
  } finally {
    app.stop();
  }
});
test("failed refresh keeps the previous catalog, never the exception", async () => {
  const { app, store } = fixture((_, p) => {
    if (p.refresh) throw new Error("private-error");
    return response("one");
  });
  await app.run(key(local), true);
  const row = app.read(key(local));
  assert.equal(row.failures, 1);
  assert.deepEqual(row.current[0].ids, ["one"]);
  assert.ok(!JSON.stringify([...store]).includes("private"));
  app.stop();
});
test("explicit acceptance and reset", async () => {
  const { app } = fixture((_, p) => (p.refresh ? response("one") : response("one", "two")));
  await app.run(key(local), true);
  assert.equal(app.read(key(local)).missing.length, 1);
  app.accept(key(local));
  assert.equal(app.read(key(local)).missing.length, 0);
  app.forget(key(local));
  assert.deepEqual(app.read(key(local)), {});
  app.stop();
});
test("dispose and overlapping runs do not commit late results", async () => {
  let done;
  const { app, calls, store } = fixture(
    () =>
      new Promise((resolve) => {
        done = resolve;
      }),
  );
  const pending = app.run(key(local));
  await new Promise((r) => setImmediate(r));
  await app.run(key(local));
  app.stop();
  done(response("late"));
  await pending;
  assert.equal(calls.length, 1);
  assert.equal(store.size, 0);
});
