// Model Keeper · Hermes Desktop. One ESM module, no build step.
import { host } from "@hermes/plugin-sdk";
import { createElement as h, useEffect, useState } from "react";

const minute = 60000;
const periods = [15, 30, 45, 60, 120, 360];
const keyOf = (r) => JSON.stringify([r.connectionId, r.profile, r.targetProfile]);
const valid = (text) =>
  typeof text === "string" && text.trim() && text.length <= 512 && !/[\x00-\x1f]/.test(text);
const stamp = (t) =>
  t
    ? new Date(t).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" })
    : "Not checked";
const total = (rows) => rows.reduce((a, r) => a + r.ids.length, 0);

// The result also contains pricing, endpoints and account usage. Never persist it wholesale.
export function inventory(result) {
  const map = new Map();
  for (const p of result?.providers ?? []) {
    if (!valid(p?.slug) || p.authenticated === false || !Array.isArray(p.models)) continue;
    const ids = p.models.filter(valid);
    if (ids.length) map.set(p.slug, new Set([...(map.get(p.slug) || []), ...ids]));
  }
  if (!map.size) throw new Error("Empty catalog");
  const rows = [...map].map(([slug, ids]) => ({ slug, ids: [...ids].sort() }));
  if (JSON.stringify(rows).length > 160000) throw new Error("Snapshot too large");
  return rows.sort((a, b) => a.slug.localeCompare(b.slug));
}

export function difference(rows, reference) {
  const ref = new Map(reference.map((r) => [r.slug, new Set(r.ids)]));
  return rows.flatMap((r) =>
    r.ids.filter((id) => !ref.get(r.slug)?.has(id)).map((id) => `${r.slug} / ${id}`),
  );
}

// A disappearance is evidence for review, not proof of retirement or of an outage.
export function compare(previous, current, at) {
  const base = previous?.baseline || current;
  const missing = difference(base, current);
  const added = difference(current, base);
  return {
    current,
    baseline: missing.length ? base : current,
    added,
    missing,
    at,
    accepted: missing.length ? previous.accepted : at,
    failures: 0,
    attempted: at,
  };
}

export function dueAt(record, period) {
  if (!record?.attempted) return 0;
  const delay = record.failures ? Math.min(period, 10 * 2 ** (record.failures - 1)) : period;
  return record.attempted + delay * minute;
}

export function keeper(ctx, api = host) {
  const storage = ctx.storage;
  const prefs = () => storage.get("schedule.v2", {});
  const period = () => (periods.includes(prefs().minutes) ? prefs().minutes : 45);
  const selected = () => new Set(prefs().enabled || []);
  const read = (key) => storage.get("snapshot:" + key, {});
  const listeners = new Set();
  let routes = [],
    timer,
    busy = "",
    error = "",
    stopped = false,
    running = false;
  const emit = () => {
    if (!stopped) for (const notify of listeners) notify();
  };
  const save = (key, data) => {
    storage.set("snapshot:" + key, data);
    if (JSON.stringify(read(key)) !== JSON.stringify(data)) throw new Error("Storage unavailable");
  };
  async function discover() {
    const all = await api.profileRoutes();
    return [
      ...new Map(
        all
          .filter(
            (r) => r.mode === "local" && [r.connectionId, r.profile, r.targetProfile].every(valid),
          )
          .map((r) => [keyOf(r), r]),
      ).values(),
    ];
  }
  function schedule() {
    clearTimeout(timer);
    if (stopped || running || !selected().size) return;
    const known = routes.filter((r) => selected().has(keyOf(r)));
    const due = known.map((r) => dueAt(read(keyOf(r)), period()));
    const next = due.length && !error ? Math.min(...due) - Date.now() : 10 * minute;
    timer = setTimeout(() => run(), Math.max(10000, Math.min(next, period() * minute)));
  }
  async function check(route, manual, force) {
    const key = keyOf(route);
    const before = read(key);
    if (stopped || (!manual && (!selected().has(key) || dueAt(before, period()) > Date.now())))
      return;
    busy = key;
    emit();
    const options = { spawnPriority: manual ? "foreground" : "background" };
    const ask = (refresh) =>
      api.requestProfile(route, "model.options", { explicit_only: true, refresh }, 60000, options);
    let last = before;
    try {
      // Preserve the pre-refresh picker view before a cache-busting request.
      if (manual && force && !before.baseline) {
        const initial = inventory(await ask(false));
        if (stopped) return;
        last = { ...compare(null, initial, Date.now()), attempted: 0 };
        save(key, last);
      }
      if (stopped || (!manual && !selected().has(key))) return;
      // A routine check asks Hermes to revalidate stale rows, never to clear them.
      const rows = inventory(await ask(Boolean(manual && force)));
      if (stopped) return;
      const data = compare(last, rows, Date.now());
      save(key, data);
      if (data.missing.length && !last.missing?.length) {
        api.notify?.({
          kind: "info",
          title: "Model Keeper",
          message: "A local catalog shrank. Review the differences in Settings → Plugins.",
        });
      }
    } catch {
      if (!stopped)
        save(key, {
          ...last,
          failures: Math.min((last.failures || 0) + 1, 8),
          attempted: Date.now(),
        });
    } finally {
      busy = "";
      emit();
    }
  }
  async function run(only = "", force = false) {
    if (stopped || running) return;
    running = true;
    error = "";
    emit();
    try {
      routes = await discover();
      if (only && !routes.some((r) => keyOf(r) === only)) error = "Profile no longer available.";
      for (const route of routes) {
        if (stopped) break;
        const key = keyOf(route);
        if (only ? key !== only : !selected().has(key)) continue;
        const task = () => check(route, Boolean(only), force === true);
        const locks = globalThis.navigator?.locks;
        if (locks) await locks.request("model-keeper:" + key, task);
        else await task();
      }
    } catch {
      error = "Could not load local routes or save the snapshot. Check Desktop and storage.";
    } finally {
      running = false;
      emit();
      schedule();
    }
  }
  function configure(change) {
    storage.set("schedule.v2", { ...prefs(), ...change });
    emit();
    schedule();
  }
  return {
    read,
    run,
    period,
    selected,
    configure,
    view: () => ({ routes, busy, error, running }),
    listen(fn) {
      listeners.add(fn);
      return () => listeners.delete(fn);
    },
    accept(key) {
      const data = read(key);
      if (running || !data.current || data.failures) return;
      save(key, { ...data, baseline: data.current, accepted: data.at, missing: [], added: [] });
      emit();
    },
    forget(key) {
      if (running) return;
      configure({ enabled: [...selected()].filter((s) => s !== key) });
      storage.remove("snapshot:" + key);
      emit();
    },
    start() {
      if (selected().size) timer = setTimeout(() => run(), 4000);
    },
    stop() {
      stopped = true;
      clearTimeout(timer);
      listeners.clear();
    },
  };
}

const line = "1px solid var(--border, #80808045)";
const accent = "#137866";
const flex = { display: "flex", alignItems: "center", flexWrap: "wrap", gap: 10 };
const caption = { fontSize: 12, opacity: 0.76, lineHeight: 1.55 };
const card = { border: line, borderRadius: 12, padding: 16, marginTop: 16 };
const control = {
  font: "inherit",
  color: "inherit",
  padding: "8px 11px",
  background: "var(--card,transparent)",
  border: line,
  borderRadius: 8,
  maxWidth: "100%",
};
function button(label, fn, disabled, primary = false) {
  return h(
    "button",
    {
      type: "button",
      onClick: fn,
      disabled,
      style: {
        ...control,
        cursor: disabled ? "default" : "pointer",
        opacity: disabled ? 0.6 : 1,
        ...(primary
          ? { background: accent, color: "white", borderColor: accent, fontWeight: 600 }
          : {}),
      },
    },
    label,
  );
}
function list(label, ids) {
  if (!ids?.length) return null;
  return h(
    "details",
    { style: { marginTop: 8 } },
    h("summary", { style: { cursor: "pointer", fontWeight: 600 } }, `${label} · ${ids.length}`),
    h(
      "div",
      { style: { maxHeight: 185, overflow: "auto", marginTop: 8 } },
      ids.map((id) =>
        h(
          "div",
          {
            key: id,
            style: { fontFamily: "monospace", fontSize: 12, overflowWrap: "anywhere", padding: 3 },
          },
          id,
        ),
      ),
    ),
  );
}
function Panel({ app }) {
  const [, bump] = useState(0);
  const [picked, pick] = useState("");
  const [confirm, setConfirm] = useState("");
  useEffect(() => {
    const off = app.listen(() => bump((n) => n + 1));
    app.run();
    return off;
  }, [app]);
  const { routes, busy, error, running } = app.view();
  const key = routes.some((r) => keyOf(r) === picked)
    ? picked
    : routes.length
      ? keyOf(routes[0])
      : "";
  const selected = app.selected(),
    active = selected.has(key);
  const data = app.read(key),
    rows = data.current || [];
  const toggle = () => {
    if (active) selected.delete(key);
    else selected.add(key);
    app.configure({ enabled: [...selected] });
    if (!active) app.run();
  };
  const review = Boolean(data.missing?.length);
  const status =
    busy === key && key
      ? "Refreshing…"
      : data.failures
        ? "Refresh failed · showing saved list"
        : review
          ? "Review changes"
          : rows.length
            ? "Snapshot saved"
            : "No snapshot yet";
  return h(
    "section",
    {
      style: {
        padding: "18px 4px",
        maxWidth: 820,
        fontSize: 14,
        lineHeight: 1.45,
        color: "inherit",
      },
    },
    h(
      "div",
      { style: { ...flex, justifyContent: "space-between" } },
      h("h2", { style: { margin: 0, fontSize: 23, letterSpacing: "-0.6px" } }, "Model Keeper"),
      button("Reload profiles", () => app.run(), running),
    ),
    h("p", { style: caption }, "Keep the picker up to date without switching your default model."),
    error && h("p", { role: "alert" }, error),
    !key
      ? h(
          "p",
          null,
          running
            ? "Looking for local profiles…"
            : "No local profiles found. Remote routes are excluded.",
        )
      : h(
          "div",
          null,
          h(
            "div",
            { style: { ...flex, marginTop: 20 } },
            h(
              "select",
              {
                "aria-label": "Local profile",
                value: key,
                style: { ...control, flex: "1 1 190px" },
                onChange: (e) => {
                  pick(e.target.value);
                  setConfirm("");
                },
              },
              routes.map((r) =>
                h(
                  "option",
                  { key: keyOf(r), value: keyOf(r) },
                  r.profile +
                    (r.profile !== r.targetProfile ? " → " + r.targetProfile : "") +
                    (selected.has(keyOf(r)) ? " · Auto" : ""),
                ),
              ),
            ),
            button("Check now", () => { setConfirm(""); app.run(key); }, running, true),
            button("Force refresh", () => setConfirm("force:" + key), running),
          ),
          confirm === "force:" + key && h("div", {style:card, role:"alert"},
            h("p",null,"Clear the native picker cache for this profile? If a provider fails, some options may disappear. Use Check now for a normal read."),
            h("div",{style:flex},button("Cancel",()=>setConfirm(""),false),
              button("Clear and refresh",()=>{setConfirm("");app.run(key,true)},running))),
          h(
            "div",
            { style: card },
            h(
              "div",
              { style: { ...flex, justifyContent: "space-between" } },
              h(
                "label",
                { style: flex },
                h("input", {
                  type: "checkbox",
                  style: { accentColor: accent, width: 16, height: 16 },
                  checked: active,
                  onChange: toggle,
                  disabled: running,
                }),
                "Auto-refresh this profile",
              ),
              h(
                "label",
                { style: { ...flex, fontSize: 12 } },
                "Interval for all enabled profiles",
                h(
                  "select",
                  {
                    style: control,
                    value: app.period(),
                    onChange: (e) => app.configure({ minutes: Number(e.target.value) }),
                  },
                  periods.map((n) => h("option", { key: n, value: n }, `${n} min`)),
                ),
              ),
            ),
            h(
              "div",
              { style: { ...caption, marginTop: 10 } },
              "Using Model Keeper Core on this host? Leave auto-refresh off. This timer runs only while Desktop or the Webapp is open. Check now reads without clearing; check again after background updates.",
            ),
            h(
              "div",
              { style: { ...flex, marginTop: 12 } },
              button(
                "Enable all local",
                () => {
                  app.configure({ enabled: routes.map(keyOf) });
                  app.run();
                },
                running || routes.every((r) => selected.has(keyOf(r))),
              ),
              button("Pause all", () => app.configure({ enabled: [] }), !selected.size),
              h(
                "span",
                { style: caption },
                `${routes.filter((r) => selected.has(keyOf(r))).length} of ${routes.length} enabled`,
              ),
            ),
          ),
          h(
            "div",
            { style: card },
            h(
              "div",
              { style: { ...flex, justifyContent: "space-between" } },
              h("strong", null, `${rows.length} providers · ${total(rows)} options`),
              h("span", { role: "status", style: { fontSize: 12, fontWeight: 600 } }, status),
            ),
            h("div", { style: { ...caption, margin: "4px 0 15px" } }, stamp(data.at)),
            rows.map((r) =>
              h(
                "details",
                { key: r.slug, style: { borderTop: line, padding: "12px 0" } },
                h(
                  "summary",
                  { style: { cursor: "pointer" } },
                  h(
                    "span",
                    {
                      style: {
                        float: "right",
                        fontVariantNumeric: "tabular-nums",
                        fontWeight: 600,
                      },
                    },
                    r.ids.length,
                  ),
                  r.slug,
                ),
                h(
                  "div",
                  { style: { ...flex, gap: 6, marginTop: 12, maxHeight: 210, overflow: "auto" } },
                  r.ids.map((id) =>
                    h(
                      "code",
                      {
                        key: id,
                        style: {
                          fontSize: 12,
                          padding: "4px 8px",
                          border: line,
                          borderRadius: 6,
                          overflowWrap: "anywhere",
                        },
                      },
                      id,
                    ),
                  ),
                ),
              ),
            ),
            list("New since comparison", data.added),
            list("Missing from picker", data.missing),
            review &&
              h(
                "p",
                { style: caption },
                "A missing model can mean a temporary fallback, a different login or a real retirement. Compare before accepting.",
              ),
            h(
              "div",
              { style: { ...flex, marginTop: 12 } },
              review &&
                button("Accept current list", () => app.accept(key), running || !!data.failures),
              data.at || data.failures
                ? button(
                    confirm === key ? "Confirm reset" : "Forget snapshot",
                    () => {
                      if (confirm === key) {
                        app.forget(key);
                        setConfirm("");
                      } else setConfirm(key);
                    },
                    running,
                  )
                : null,
              confirm === key && button("Cancel", () => setConfirm(""), false),
            ),
          ),
          h(
            "p",
            { style: caption },
            "Snapshots belong to local profiles, not individual logins. Forget the snapshot when changing accounts.",
          ),
        ),
  );
}

export default {
  id: "hermes-model-keeper",
  name: "Model Keeper",
  register(ctx) {
    const app = keeper(ctx);
    ctx.onDispose(() => app.stop());
    ctx.registerSettingsPage({
      id: "catalog",
      title: "Model Keeper",
      icon: "list-selection",
      render: () => h(Panel, { app }),
    });
    app.start();
  },
};
