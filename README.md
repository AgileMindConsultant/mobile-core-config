# mobile-core-config

Public, world-readable tunables for Mobile Core apps (ad caps, cooldowns, multipliers, price points,
bucket weights). This is the only public repo; the code repos are private.

- Served at `https://raw.githubusercontent.com/AgileMindConsultant/mobile-core-config/main/v1/<app_id>.json`.
- Shape: `{ "schema_version": 1, "config_version": <int, bump on every edit>, "values": { "<key>": <value> } }`.
- **Tunables only.** No keys, ad unit ids, store credentials, PII or endpoint secrets - ever.
- Keys must exist in `registry.json` (vendored export of mobile-core's `ConfigKeys`; refresh with
  `python tools/export_config_registry.py --write <path>` in mobile-core). CI (`tools/validate.py`) rejects unknown
  keys, wrong types, out-of-range numbers and secret-shaped strings. Clients also clamp and ignore bad values.
- **Game keys** (`game.*`) for app `<app_id>` must exist in `registry/<app_id>.json`, the game's overlay.
  Generate it in the game repo with mobile-core's `tools/export_game_registry.py <game_registry.json> --write`
  and copy it here; never hand-edit. `v1/<app_id>.json` is validated against `registry.json` plus its own
  overlay only. CI rejects an overlay that uses a non-`game.` key, redeclares a library key, has a NUMBER
  without `min`/`max`, a type other than NUMBER/BOOL, or more than 64 keys; an invalid overlay is rejected
  whole. Rules: registry v1 spec (AGIAAAA-3289).
- Edit through a PR; merging to `main` is live to every installed build within one fetch.
- **A/B tests** (spec on AGIAAAA-4130): add `"experiment": {"name": "<subject>_<what>_v1", "arms": ["a", "b"]}`
  and `"arm_values": {"b": {"<key>": <value>}}`. `values` is the baseline and arm `a` (no block) is the control.
  An `arm_values.a` block leaves the baseline to pre-gap-4 clients only (CI warns, E11).
  Every arm key needs a baseline in `values`. One experiment per app. Never change a live experiment's name or
  arm count; start a new `_v<n+1>` instead (CI warns). Price tests use an enrolment-only experiment with no
  `arm_values`, because SKU ids are never remote.
