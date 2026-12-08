# Per-app game key overlays

`registry/<app_id>.json` holds the remote-tunable `game.*` keys of one app, exported by mobile-core's
`tools/export_game_registry.py`. `tools/validate.py` checks `v1/<app_id>.json` against `../registry.json`
plus the overlay with the same file name. Apps with no game keys need no overlay.
