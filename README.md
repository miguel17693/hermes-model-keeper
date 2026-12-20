> **Deprecated (2026-12-20). Not needed: do not install.**
> The stale or curated Codex model lists this tried to work around came from a long-running gateway still executing code from before a fix for opaque Codex access tokens. The real fix is tracked upstream in [NousResearch/hermes-agent#172953](https://github.com/NousResearch/hermes-agent/issues/172953) (proposed fix [#172965](https://github.com/NousResearch/hermes-agent/pull/172965)). Once a gateway runs fixed code, Hermes' own catalog cache recovers by itself. This repository is archived and kept read-only for reference.

# Hermes Model Keeper 0.2.1

Keep the model picker current on a Linux VPS even if you only use Telegram. See what changed in Desktop or the Webapp when you want a visual comparison. Neither component switches your default model.

| Component | Purpose | Requirements |
| --- | --- | --- |
| **Core** | Refresh the host's native provider caches for local profiles | One-shot Python CLI with optional systemd user timer. No open Desktop, browser, gateway or chat. |
| **UI** | Inspect the picker and compare it with a saved snapshot | Desktop or Webapp. No Core needed. |

**Use one scheduler.** With Core, leave UI automatic checks off. The UI cannot inspect systemd or read Core's private state. Installing the Desktop plugin does **not** install or control Core.

## Core · Linux / VPS

Tested with Hermes Agent **1.0.2**, the standard `~/.hermes/hermes-agent` checkout, `~/.local/bin/hermes --print-runtime-command`, `/usr/bin/python3` 3.10+ and GNU utilities. Uses the existing Hermes runtime, no extra packages. Run as the normal account, not root. Private Hermes APIs and the cache schema are version-sensitive: retest after upgrades. Custom roots, remote routes, external secret injection, arbitrary custom endpoints and AWS SDK autodetection are outside the supported scope.

Review and extract the [release ZIP](https://github.com/miguel17693/hermes-model-keeper/releases/tag/v0.2.1). Run the following in its `hermes-model-keeper` folder. First **Pause all** in any older UI and reload or close old windows. Remove other cron entries for this work. If migrating from `hermes-catalog.timer`, keep it running until the trial succeeds.

```sh
sh core/install.sh                         # files only; no scheduler enabled
keeper="$HOME/.local/lib/hermes-model-keeper/keeper.py"
/usr/bin/python3 -I "$keeper" --trial --force
python3 -m json.tool "$HOME/.local/state/hermes-model-keeper/status.json"
```

This is a **real** pass, not a dry run. `--trial` permits manual migration checks between legacy runs only if there is enough time. `--force` probes fresh rows too; it never clears the cache. To test a subset first, add `--profile default` or repeat `--profile` with a local name (results in `selection.json`). Then run the full trial. Check the exit code, expected profiles, provider states and actual picker. **On errors, do not switch.**

### Activate after a successful full trial

```sh
# Migration only: skip these first two commands if no legacy timer exists.
systemctl --user disable --now hermes-catalog.timer
systemctl --user is-active hermes-catalog.service
# Continue only with the old timer disabled and no old pass running:
systemctl --user enable --now hermes-model-keeper.timer
systemctl --user list-timers hermes-model-keeper.timer
journalctl --user -u hermes-model-keeper.service -n 20
```

The persistent timer checks every 15 minutes. A user manager must be running (for logout persistence check `loginctl show-user "$USER" -p Linger` with your administrator). No systemd user manager? The installer copies the CLI only. Use **one** external scheduler instead, for example this user crontab entry:

```cron
*/15 * * * * /usr/bin/python3 -I "$HOME/.local/lib/hermes-model-keeper/keeper.py" --scheduled
```

Core refuses normal runs with an active legacy scheduler, skips overlapping passes via a host file lock and suppresses scheduled triggers within 10 minutes of a full pass. Arbitrary third-party jobs and browser timers cannot be detected reliably.

To pause: `systemctl --user disable --now hermes-model-keeper.timer` (or remove the crontab entry). Let any running service finish. To roll back, only then re-enable your previous timer with `systemctl --user enable --now hermes-catalog.timer`. To remove Core, remove any external schedule and run `sh core/install.sh uninstall`. It leaves the native caches, lock file and local reports in place.

### Behavior and disclosure

- Discovers the default home and local `~/.hermes/profiles/*` directories with `config.yaml`, excluding linked homes/configs. Three workers maximum, one isolated Hermes process per profile, 45 seconds per process. The service has a 12-minute ceiling; very large installations may need a different schedule.
- Uses Hermes's authenticated prefetch inventory and exclusions. Checks fingerprint and age (normally 40 minutes, ahead of the one-hour TTL). Calls `provider_model_ids(force_refresh=True)` **without** the picker's cache-reset path. Only accepts well-formed non-empty lists not tagged by Hermes as curated fallback. Re-reads the latest JSON under the native lock, checks for identity/row changes, atomically replaces the file and reads it back. No copying between profiles.
- Nous and OpenRouter use separate Hermes manifests; `manifest` means available, not proof of a fresh account probe. Failed probes leave earlier rows and timestamps intact, including pre-existing fallback rows. A failed due row is retried at the next scheduled check. A stale record can still lose gated models in Hermes. A shorter, untagged list may be legitimate. Other clients can change the cache independently.
- `~/.local/state/hermes-model-keeper/status.json` contains local profile names, provider slugs, timestamps, outcomes and counts, not raw responses, tokens or model IDs. The journal receives aggregate counts. Exit `0`: completed without reported errors or duplicate scheduled trigger; `1`: partial failure; `2`: setup/runtime error; `75`: conflict or unsafe trial window. An empty provider map means no eligible provider, **not** a successful live probe.
- If the default-root Anthropic OAuth access token is within five minutes of expiry, the pass first runs one Hermes credential-pool refresh (the recovery a chat uses after a 401) in a bounded subprocess. That can rotate the token pair in `auth.json` and contact Anthropic's token endpoint; failures are ignored and reported through normal provider results. Other expired or revoked grants still need a chat or `hermes auth`.
- The CLI starts local processes, imports Hermes internals and uses Hermes's own profile environment and credential resolution. It can contact configured provider and catalog servers through Hermes, consume discovery rate limits and update native model and manifest caches. No inference, telemetry, token export, sign-in or configuration commands. Use only with trusted local profiles and plugins. Write guards are defense in depth, not a sandbox.

**Why not a Python plugin hook?** [Idle tasks](https://hermesagent.com/docs/developer-guide/plugins#run-a-job-when-hermes-is-idle-ctxregister_idle_task) have a one-hour interval floor and depend on host maintenance. The built-in cron ticker drives scheduled jobs. A separate CLI can refresh before expiry without installing Python code into a running gateway or depending on UI uptime. There is deliberately no `__init__.py` plugin entry point.

## UI · Desktop / Webapp

In **Plugins → Install from Git**, use `https://github.com/miguel17693/hermes-model-keeper`, select **Desktop**, review the pin and enable. Alternatively place only `desktop/plugin.js` at `$HERMES_HOME/desktop-plugins/hermes-model-keeper/plugin.js` in the serving app's home. Use one method. Reload desktop plugins or reopen the app. Requires a matching [Desktop SDK](https://hermesagent.com/docs/developer-guide/desktop-plugin-sdk) with settings pages and profile routes.

![Model Keeper settings in an anonymized demo host](docs/panel.png)

*Demo of UI-only mode. Counts include picker variants, not necessarily different base models.*

1. In **Settings → Plugins → Model Keeper**, select a local route and click **Check now**. Normal and scheduled calls use `model.options` with `explicit_only: true, refresh: false`. Hermes may revalidate stale lists in the background. Check again to see changes. **Force refresh** requires confirmation: it can clear the entire profile picker and a failed provider may leave a fallback.
2. If not using Core, optionally enable UI checks for one profile or all current local routes (45 minutes by default). Scheduling starts off, including on upgrade from 0.1.x. **Pause all** stops future checks, not requests in flight. Failed or empty inventories preserve the comparison and retry with backoff.
3. Review missing IDs before **Accept current list**. A route snapshot is not a per-login entitlement or a restore point. Before changing accounts or uninstalling, **Pause all**, use **Forget snapshot** and confirm per route, then disable/remove the plugin.

The ESM panel uses the SDK and React, no shell or direct HTTP. It lists registered routes and may wake selected local backends. Hermes can contact providers including custom endpoints. Plugin storage retains route identifiers, scheduling preferences, attempt times, failure counts, provider and model IDs and comparison snapshots. IDs may identify private deployments. It does not store full RPC responses, usage data or credentials. Remote routes are excluded.

## Verification

```sh
python3 -B -m unittest discover -s tests -v
node --experimental-vm-modules --test tests/*.mjs
hermes plugins validate . --install-deps
systemd-analyze --user verify core/hermes-model-keeper.service core/hermes-model-keeper.timer
```

The validator skips the Python capability probe for the Desktop entry and can warn about private imports in the **separately invoked CLI**. It does not test the host service. See [changes](CHANGELOG.md).

## En español

**Core** mantiene los catálogos del servidor aunque solo uses Telegram. **La interfaz es opcional**: compara listas y funciona sin Core. Nunca actives dos programadores para los mismos perfiles.

En Linux, desde el ZIP descomprimido ejecuta `sh core/install.sh` y después `/usr/bin/python3 -I ~/.local/lib/hermes-model-keeper/keeper.py --trial --force`. Es una prueba real. Revisa `~/.local/state/hermes-model-keeper/status.json` y el selector. Si hay errores, conserva el programador anterior. Solo tras una pasada completa correcta, desactiva `hermes-catalog.timer` si existe, comprueba que su servicio ha acabado y ejecuta `systemctl --user enable --now hermes-model-keeper.timer`.

Para apagarlo usa `systemctl --user disable --now hermes-model-keeper.timer`; para quitarlo, `sh core/install.sh uninstall`. En **Ajustes → Plugins → Model Keeper**, usa **Check now**. Si ya tienes Core, deja la programación de la interfaz apagada. **Force refresh** puede vaciar la caché nativa y requiere confirmación. Si falla el proveedor, Core conserva la fila anterior sin rejuvenecerla: una credencial rechazada o una cuota agotada pueden seguir ocultando modelos.

MIT · Independent community project. Not affiliated with Nous Research.
