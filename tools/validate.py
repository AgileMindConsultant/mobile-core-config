#!/usr/bin/env python3
"""CI guard for the PUBLIC config repo (spec 7.1; per-app overlay: registry v1 spec section 7).

Each v1/<app>.json is validated against the union of registry.json (the vendored
library ConfigKeys export) and, if present, registry/<app>.json (that game's
overlay, produced by mobile-core's tools/export_game_registry.py).

Fails if:
- an overlay is invalid: bad JSON or root, a key not matching ^game\\.<segments>$ (R1),
  a key that redeclares a library key (R2), a type other than NUMBER/BOOL (R5),
  a NUMBER without min and max or with default outside them (R4), or over 64 keys (R6);
- a v1/*.json is invalid JSON; lacks schema_version == 1 or an integer config_version >= 0;
  holds a key in neither registry (a game. key with no overlay is called out by name);
  holds a wrong-typed or out-of-range value; or contains a secret-shaped string
  (ad unit id, API key, token, e-mail, long opaque string).
"""
import glob
import json
import os
import re
import sys

SECRET_RE = re.compile(
    r"ca-app-pub-|AIza[0-9A-Za-z_-]{20,}|ghp_|github_pat_|sk_live_|BEGIN [A-Z ]*PRIVATE KEY|"
    r"[\w.+-]+@[\w-]+\.[\w.]+|[A-Za-z0-9+/=_-]{32,}"
)
GAME_KEY_RE = re.compile(r"^game\.[a-z0-9_]+(\.[a-z0-9_]+)*$")
MAX_GAME_KEYS = 64
OVERLAY_TYPES = ("NUMBER", "BOOL")


def strings(value):
    if isinstance(value, dict):
        for k, v in value.items():
            yield k
            yield from strings(v)
    elif isinstance(value, list):
        for v in value:
            yield from strings(v)
    elif isinstance(value, str):
        yield value


def is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def load_json(path, problems):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except ValueError as e:
        problems.append("%s: invalid JSON (%s)" % (path, e))
        return None


def check_overlay(path, library, problems):
    """Return the overlay's keys, or None if the overlay is invalid (never a partial merge)."""
    before = len(problems)
    doc = load_json(path, problems)
    if doc is None:
        return None
    if not isinstance(doc, dict) or set(doc) != {"schema_version", "keys"} \
            or not isinstance(doc["keys"], dict):
        problems.append("%s: root must have exactly schema_version and keys (an object)" % path)
        return None
    if not is_int(doc["schema_version"]) or doc["schema_version"] != 1:
        problems.append("%s: schema_version must be 1" % path)
    keys = doc["keys"]
    if len(keys) > MAX_GAME_KEYS:
        problems.append("%s: %d keys exceeds the limit of %d (R6)" % (path, len(keys), MAX_GAME_KEYS))
    for key, meta in keys.items():
        if key in library:
            problems.append("%s: %r redeclares a library key (R2)" % (path, key))
            continue
        if not GAME_KEY_RE.match(key):
            problems.append("%s: %r must match game.<segment>[.<segment>...] (R1)" % (path, key))
            continue
        if not isinstance(meta, dict):
            problems.append("%s: %s must be an object" % (path, key))
            continue
        t = meta.get("type")
        if t not in OVERLAY_TYPES:
            problems.append("%s: %s type %r; only NUMBER and BOOL may be remote tunable (R5)" % (path, key, t))
        elif t == "NUMBER":
            lo, hi, d = meta.get("min"), meta.get("max"), meta.get("default")
            if not (is_num(lo) and is_num(hi) and is_num(d)):
                problems.append("%s: %s NUMBER needs numeric default, min and max (R4)" % (path, key))
            elif not lo <= d <= hi:
                problems.append("%s: %s needs min <= default <= max, got %s <= %s <= %s (R4)" % (path, key, lo, d, hi))
        elif not isinstance(meta.get("default"), bool):
            problems.append("%s: %s BOOL needs a bool default" % (path, key))
    return None if len(problems) > before else keys


def check_values(path, doc, registry, has_overlay, problems):
    if not isinstance(doc, dict) or set(doc) != {"schema_version", "config_version", "values"}:
        problems.append("%s: root must have exactly schema_version, config_version, values" % path)
        return
    if not is_int(doc["schema_version"]) or doc["schema_version"] != 1:
        problems.append("%s: schema_version must be 1" % path)
    if not is_int(doc["config_version"]) or doc["config_version"] < 0:
        problems.append("%s: config_version must be an integer >= 0" % path)
    if not isinstance(doc["values"], dict):
        problems.append("%s: values must be an object" % path)
        return
    for key, value in doc["values"].items():
        meta = registry.get(key)
        if meta is None:
            if key.startswith("game.") and not has_overlay:
                problems.append("%s: game key %r but no valid registry/%s overlay"
                                % (path, key, os.path.basename(path)))
            else:
                problems.append("%s: key %r is not in the registry for this app" % (path, key))
            continue
        t = meta["type"]
        if t == "NUMBER":
            if not is_num(value):
                problems.append("%s: %s must be a number" % (path, key))
            elif (meta.get("min") is not None and value < meta["min"]) or \
                    (meta.get("max") is not None and value > meta["max"]):
                problems.append("%s: %s=%s outside [%s, %s]" % (path, key, value, meta.get("min"), meta.get("max")))
        elif t == "BOOL" and not isinstance(value, bool):
            problems.append("%s: %s must be a bool" % (path, key))
        elif t == "STRING" and not isinstance(value, str):
            problems.append("%s: %s must be a string" % (path, key))
        elif t == "JSON" and not isinstance(value, dict):
            problems.append("%s: %s must be an object" % (path, key))
    for s in strings(doc["values"]):
        if SECRET_RE.search(s):
            problems.append("%s: secret-shaped string %r" % (path, s[:24]))


def validate(root):
    """Return (problem list, number of v1 files checked) for the repo at root."""
    problems = []
    with open(os.path.join(root, "registry.json"), encoding="utf-8") as f:
        library = json.load(f)["keys"]
    files = sorted(glob.glob(os.path.join(root, "v1", "*.json")))
    if not files:
        problems.append("no v1/*.json files")
    overlays = {}
    for opath in sorted(glob.glob(os.path.join(root, "registry", "*.json"))):
        overlays[os.path.basename(opath)] = check_overlay(opath, library, problems)
    for path in files:
        doc = load_json(path, problems)
        if doc is None:
            continue
        game = overlays.get(os.path.basename(path))
        registry = dict(library)
        registry.update(game or {})
        check_values(path, doc, registry, game is not None, problems)
    return problems, len(files)


def main():
    root = sys.argv[1] if len(sys.argv) > 1 else "."
    problems, count = validate(root)
    for p in problems:
        print("FAIL ", p)
    if problems:
        sys.exit(1)
    print("OK    %d file(s) valid against registry.json plus per-app overlays" % count)


if __name__ == "__main__":
    main()
