# Hermes Model Keeper

> Local 0.1.1 release candidate, not the public v0.1.0 shown below. Desktop and Hermes Webapp: **Check now** and scheduled checks use `refresh: false`, so Hermes can renew stale rows in the background without first clearing all providers. Check again to see background changes. **Force refresh** requires separate confirmation and may replace the native list with a fallback. Only one scheduler should be enabled. An OS service remains separate and can run when both interfaces are closed.

Keep an eye on the models **Hermes Desktop actually shows**. Schedule a refresh for a local profile, expand a provider to see its model IDs, and review additions and disappearances without changing your default model.

![Model Keeper settings shown in a local demo host](docs/panel.png)

*The actual settings component rendered in a local test host with an anonymized profile. Counts include picker variants, not just distinct base models.*

## Install

Requires Hermes Agent **1.0.2 or newer** with a matching Desktop build that supports settings pages, `host.profileRoutes()` and `host.requestProfile()`. This is a community Desktop plugin, not a headless gateway service.

In **Hermes Desktop → Plugins → Install from Git**, paste `https://github.com/miguel17693/hermes-model-keeper`, select **Desktop**, review the commit and enable the plugin. Open **Settings → Plugins → Model Keeper**. If the page has not appeared, reopen Desktop and check that the plugin is enabled. No Python dependencies, additional API keys or build tools are required.

For a manual install, download a [release](https://github.com/miguel17693/hermes-model-keeper/releases), review it and put `desktop/plugin.js` at `$HERMES_HOME/desktop-plugins/hermes-model-keeper/plugin.js` in the Desktop app's home. Use only one installation method.

1. Select a local profile and press **Refresh now**. The first run captures the existing non-empty picker view before requesting a fresh list.
2. Turn on **Auto-refresh this profile** or **Enable all local**. Scheduling is off by default. The latter opts in the current local roster, not future profiles. Remote routes are excluded.
3. Choose 15, 30, **45** (default), 60, 120 or 360 minutes. The interval applies to all selected profiles. Desktop checks due profiles at startup and then sleeps until the next deadline. Close Desktop to stop the timer. **Pause all** cancels future refreshes, not a request already sent.
4. Review **Missing from picker** before choosing **Accept current list**. An outage, plan change, account switch or actual model retirement can all look like a removal. A non-empty list with no losses advances the comparison automatically. Failed or empty responses preserve the last snapshot and retry with increasing delays (10, 20, 40 minutes, capped at your interval).

**Important:** this is a comparison backup, not an entitlement store. The public `model.options` RPC does not certify that every row is live or expose a stable account identity. Hermes can clear its native cache during a refresh and show a built-in fallback. Model Keeper does not write into that cache, restore a missing model into the picker, change authentication, or claim a saved model is still callable. A first snapshot can itself be stale. Fix sign-in or provider issues in Hermes, then refresh. Reopen an already-open picker if necessary. Do not schedule a second updater on the same profiles.

## Data and behavior

- Uses only the [Desktop SDK](https://hermesagent.com/docs/developer-guide/desktop-plugin-sdk), React and standard browser facilities. Web Locks serialize work for a route across windows where available. Each window processes its queue sequentially. There is no background daemon, shell, direct network client, telemetry, token handling, inference or self-updater.
- Desktop enumerates registered routes. For selected local profiles it may wake a backend and call `model.options` with `explicit_only: true` and `refresh: true` (also `false` for the first snapshot). This is a **full Hermes picker refresh**, not just Codex. Hermes may contact configured providers, including custom endpoints, and catalog services, using its own credentials. Its exclusions, rate limits and provider-specific discovery rules apply. No model or config changes are requested.
- Plugin storage keeps route identifiers (connection, profile and target), interval, enabled set, attempt times, failure counts, provider slugs, model IDs and differences. Provider replies can contain usage, account and endpoint metadata; these are not saved. IDs may identify private deployments. Do not share the storage. The snapshot is per route, **not per login**. Use **Forget snapshot** twice before switching accounts or removing a profile; it also pauses that profile. Pause all and forget snapshots before uninstalling if you want to remove the saved comparisons.
- No continuous availability guarantee: sleeping computers, a closed app or unavailable gateways can delay checks. The SDK cannot refresh a profile whose first inventory is entirely empty. A snapshot over 160,000 serialized characters is rejected. For the underlying cache behavior see [Model Catalog](https://hermesagent.com/docs/reference/model-catalog).

## Development

```sh
node --experimental-vm-modules --test tests/*.mjs
hermes plugins validate . --install-deps
```

Node 18+ tests run offline against the same ESM source, with isolated SDK doubles. The catalog validator skips the Python capability probe because this package has only a Desktop entry point. For a manual smoke test, choose a local profile, refresh, expand a provider, switch profiles, then pause and reset. Verify the default model never changes.

## En español

En **Ajustes → Plugins → Model Keeper**, elige un perfil y pulsa **Refresh now**. Activa **Auto-refresh this profile** para ese perfil o **Enable all local** para los perfiles locales actuales. El intervalo recomendado es de 45 minutos con Desktop abierto. Si desaparecen opciones, compara las listas antes de aceptarlas. La copia sirve para revisar cambios, no para recuperar permisos. Pulsa **Forget snapshot** antes de cambiar de cuenta.

MIT · Independent community project. Not affiliated with Nous Research.
