# Changelog

## 0.2.0

- New standalone Linux Core with a one-pass CLI and optional systemd user timer. No open UI or gateway required. Installing the Desktop plugin does not run or install Core.
- Probe authenticated providers in isolated processes, reject tagged fallbacks, recheck identity and merge under the native cache lock. Private local status reports include partial failures.
- Desktop/Webapp: Check now and scheduled reads no longer clear the picker. A full reset is a separate, confirmed action. Existing snapshots remain; automatic UI checks require fresh opt-in after upgrading from 0.1.x. Leave them off with Core.
- Compatibility: Core uses version-sensitive Hermes catalog internals, tested on Linux with Hermes Agent 1.0.2. It cannot fix rejected credentials, expired grants or provider outages. See README for the migration and rollback checks.

## 0.1.0

- Initial Desktop panel with local route selection, scheduled refreshes and per-route comparison snapshots.
