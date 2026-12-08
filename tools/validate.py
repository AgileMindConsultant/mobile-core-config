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

Experiments (gap 4 spec on AGIAAAA-4130): a v1 file may add "experiment"
{name, arms} and "arm_values" {arm: {key: value}}. Fails if: experiment is not one
object (E1); its name is not ^[a-z0-9_]+_v[0-9]+$ within 40 chars; its arms are not
a 2-8 positional prefix of a..h (E2); arm_values appears without experiment (E6);
an arm block names an undeclared arm (E5); an arm key is missing from values (E4);
or an arm value fails the same key, type, range and secret checks as values.
With --base-ref REF, a file whose experiment keeps its name but changes its arm
count against REF gets an advisory warning (E10); it does not fail. A REF that does
not resolve to a commit is reported as a warning, so the E10 check never goes quiet.
An arm_values.a block is also an advisory warning (E11): arm a is the control by
having no block, so with one, the values baseline is read only by pre-gap-4 clients.
"""
import glob
import json
import os
import re
import subprocess
import sys

SECRET_RE = re.compile(
    r"ca-app-pub-|AIza[0-9A-Za-z_-]{20,}|ghp_|github_pat_|sk_live_|BEGIN [A-Z ]*PRIVATE KEY|"
    r"[\w.+-]+@[\w-]+\.[\w.]+|[A-Za-z0-9+/=_-]{32,}"
)
GAME_KEY_RE = re.compile(r"^game\.[a-z0-9_]+(\.[a-z0-9_]+)*$")
MAX_GAME_KEYS = 64
OVERLAY_TYPES = ("NUMBER", "BOOL")
BUCKET_NAMES = ["a", "b", "c", "d", "e", "f", "g", "h"]
EXPERIMENT_NAME_RE = re.compile(r"^[a-z0-9_]+_v[0-9]+$")
MAX_EXPERIMENT_NAME = 40
REQUIRED_ROOT = {"schema_version", "config_version", "values"}
OPTIONAL_ROOT = {"experiment", "arm_values"}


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


def check_entries(path, label, entries, registry, has_overlay, problems):
    for key, value in entries.items():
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
                problems.append("%s: %s%s must be a number" % (path, label, key))
            elif (meta.get("min") is not None and value < meta["min"]) or \
                    (meta.get("max") is not None and value > meta["max"]):
                problems.append("%s: %s%s=%s outside [%s, %s]"
                                % (path, label, key, value, meta.get("min"), meta.get("max")))
        elif t == "BOOL" and not isinstance(value, bool):
            problems.append("%s: %s%s must be a bool" % (path, label, key))
        elif t == "STRING" and not isinstance(value, str):
            problems.append("%s: %s%s must be a string" % (path, label, key))
        elif t == "JSON" and not isinstance(value, dict):
            problems.append("%s: %s%s must be an object" % (path, label, key))
    for s in strings(entries):
        if SECRET_RE.search(s):
            problems.append("%s: secret-shaped string %r" % (path, s[:24]))


def check_experiment(path, doc, registry, has_overlay, problems, warnings):
    exp = doc.get("experiment")
    arm_values = doc.get("arm_values")
    if exp is None:
        if arm_values is not None:
            problems.append("%s: arm_values without experiment (E6)" % path)
        return
    if not isinstance(exp, dict) or set(exp) != {"name", "arms"}:
        problems.append("%s: experiment must be one object with exactly name and arms (E1)" % path)
        return
    name, arms = exp["name"], exp["arms"]
    if not isinstance(name, str) or len(name) > MAX_EXPERIMENT_NAME or not EXPERIMENT_NAME_RE.match(name):
        problems.append("%s: experiment name %r must match <subject>_<what>_v<n>, max %d chars"
                        % (path, name, MAX_EXPERIMENT_NAME))
    if not isinstance(arms, list) or not 2 <= len(arms) <= len(BUCKET_NAMES) \
            or arms != BUCKET_NAMES[:len(arms)]:
        problems.append("%s: experiment arms %r must be a 2-8 prefix of %s (E2)" % (path, arms, BUCKET_NAMES))
        return
    if arm_values is None:
        return  # enrolment only, e.g. a price test (spec section 6)
    if not isinstance(arm_values, dict):
        problems.append("%s: arm_values must be an object" % path)
        return
    for arm, block in arm_values.items():
        if arm not in arms:
            problems.append("%s: arm_values.%s is not a declared arm (E5)" % (path, arm))
            continue
        if not isinstance(block, dict):
            problems.append("%s: arm_values.%s must be an object" % (path, arm))
            continue
        for key in block:
            if key not in doc["values"]:
                problems.append("%s: arm_values.%s.%s has no baseline in values (E4)" % (path, arm, key))
        check_entries(path, "arm_values.%s." % arm, block, registry, has_overlay, problems)
        if arm == "a" and block:
            baseline = ", ".join("%s (arm a reads %s; a pre-gap-4 client reads %s)"
                                 % (k, json.dumps(v), json.dumps(doc["values"].get(k)))
                                 for k, v in sorted(block.items()) if k in doc["values"])
            if baseline:
                warnings.append("%s: arm_values.a overrides %s. Arm a is the control by having no "
                                "block, so the values baseline now reaches only pre-gap-4 clients, a "
                                "setting no arm tests. Fine if deliberate (E11)" % (path, baseline))


def check_values(path, doc, registry, has_overlay, problems, warnings):
    if not isinstance(doc, dict) or not REQUIRED_ROOT <= set(doc) <= REQUIRED_ROOT | OPTIONAL_ROOT:
        problems.append("%s: root must have schema_version, config_version, values and optionally "
                        "experiment, arm_values" % path)
        return
    if not is_int(doc["schema_version"]) or doc["schema_version"] != 1:
        problems.append("%s: schema_version must be 1" % path)
    if not is_int(doc["config_version"]) or doc["config_version"] < 0:
        problems.append("%s: config_version must be an integer >= 0" % path)
    if not isinstance(doc["values"], dict):
        problems.append("%s: values must be an object" % path)
        return
    check_entries(path, "", doc["values"], registry, has_overlay, problems)
    check_experiment(path, doc, registry, has_overlay, problems, warnings)


def ref_resolves(root, base_ref):
    try:
        subprocess.run(["git", "-C", root, "rev-parse", "--verify", "--quiet", "%s^{commit}" % base_ref],
                       capture_output=True, check=True)
    except (subprocess.CalledProcessError, OSError):
        return False
    return True


def base_experiment(root, rel, base_ref):
    """The experiment at base_ref, or None (also when rel is new; check ref_resolves first)."""
    try:
        out = subprocess.run(["git", "-C", root, "show", "%s:%s" % (base_ref, rel)],
                             capture_output=True, text=True, check=True).stdout
        exp = json.loads(out).get("experiment")
    except (subprocess.CalledProcessError, ValueError, AttributeError, OSError):
        return None
    return exp if isinstance(exp, dict) else None


def advisories(root, files, base_ref):
    """E10: an experiment name is immutable once live, and so is its arm count."""
    if not ref_resolves(root, base_ref):
        return ["--base-ref %r does not resolve to a commit (shallow checkout or renamed branch?); "
                "the E10 arm-count check did not run" % base_ref]
    notes = []
    for path in files:
        rel = os.path.relpath(path, root).replace(os.sep, "/")
        try:
            with open(path, encoding="utf-8") as f:
                exp = json.load(f).get("experiment")
        except (ValueError, AttributeError):
            continue
        old = base_experiment(root, rel, base_ref)
        if isinstance(exp, dict) and old and old.get("name") == exp.get("name") \
                and isinstance(old.get("arms"), list) and isinstance(exp.get("arms"), list) \
                and len(old["arms"]) != len(exp["arms"]):
            notes.append("%s: experiment %r changes arm count %d -> %d; that reshuffles every cohort. "
                         "Use a new name with the next _v suffix (E10)"
                         % (rel, exp.get("name"), len(old["arms"]), len(exp["arms"])))
    return notes


def validate(root):
    """Return (problem list, number of v1 files checked, warning list) for the repo at root."""
    problems, warnings = [], []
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
        check_values(path, doc, registry, game is not None, problems, warnings)
    return problems, len(files), warnings


def main():
    args = sys.argv[1:]
    base_ref = None
    if "--base-ref" in args:
        i = args.index("--base-ref")
        base_ref = args[i + 1]
        del args[i:i + 2]
    root = args[0] if args else "."
    problems, count, warnings = validate(root)
    if base_ref:
        warnings += advisories(root, sorted(glob.glob(os.path.join(root, "v1", "*.json"))), base_ref)
    for note in warnings:
        print("WARN ", note)
    for p in problems:
        print("FAIL ", p)
    if problems:
        sys.exit(1)
    print("OK    %d file(s) valid against registry.json plus per-app overlays" % count)


if __name__ == "__main__":
    main()
