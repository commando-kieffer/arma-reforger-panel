"""Scenario discovery across installed addons, and the merged scenario list.

Each server has its own scan cache (servers.py), holding the results per
addon dir by `meta`/`.rdb` mtime so unchanged addons are not re-read. The
status endpoint only ever reads that cache; a real scan happens when the user
clicks "Rescan".
"""

import json
import os
import threading
import time

from ...log import logger
from ..server_config import read_config
from .addons import (
    addon_name_from_gproj,
    candidate_addon_roots,
    find_addons,
    scenarios_from_meta,
    scenarios_from_rdb,
)
from .catalog import SCENARIO_NAME_OVERRIDES, VANILLA_SCENARIOS, apply_name_override

# One scan at a time, whichever the server: they all read the disk.
_SCAN_LOCK = threading.Lock()
# Last scan result of each server, by server id.
_last_scan: dict = {}


def _remember(server, scenarios, diag):
    _last_scan[server.id] = {"scenarios": scenarios, "diag": diag, "ts": time.time()}


def _scan_cache_load(server):
    try:
        with open(server.scan_cache_file) as f:
            data = json.load(f)
        return data.get("mods", {}), data.get("mtimes", {})
    except (OSError, json.JSONDecodeError):
        return {}, {}


def _scan_cache_save(server, mods, mtimes):
    try:
        os.makedirs(os.path.dirname(server.scan_cache_file), exist_ok=True)
        with open(server.scan_cache_file, "w") as f:
            json.dump({"mods": mods, "mtimes": mtimes, "saved_at": time.time()}, f)
    except OSError as e:
        logger.warning("could not write scenario cache: %s", e)


def _flatten(mods):
    flat = []
    for sids in mods.values():
        flat.extend(sids)
    return flat


def _discover_locked(server, force_rescan):
    """Actual scan work. Caller must hold _SCAN_LOCK."""
    diag = {"candidates_tried": [], "addons_scanned": 0,
            "mods_with_scenarios": 0, "scenarios_total": 0, "errors": []}

    cache_mods, cache_mtimes = ({}, {}) if force_rescan else _scan_cache_load(server)
    fresh_mods, fresh_mtimes = {}, {}

    seen_addon_dirs = set()
    addons_scanned = 0

    for root, is_vanilla in candidate_addon_roots(server):
        diag["candidates_tried"].append({"path": root, "vanilla": is_vanilla})
        for addon_dir, meta_path, rdb_path in find_addons(root):
            real_dir = os.path.realpath(addon_dir)
            if real_dir in seen_addon_dirs:
                continue
            seen_addon_dirs.add(real_dir)
            addons_scanned += 1

            # Cache key tracks both files so we re-scan if either changes.
            cache_key = real_dir
            try:
                meta_mtime = os.path.getmtime(meta_path) if meta_path else 0
                rdb_mtime  = os.path.getmtime(rdb_path) if rdb_path else 0
                mtime = max(meta_mtime, rdb_mtime)
            except OSError as e:
                diag["errors"].append(f"{cache_key}: stat failed ({e})")
                continue

            if cache_mtimes.get(cache_key) == mtime and cache_key in cache_mods:
                fresh_mods[cache_key] = cache_mods[cache_key]
                fresh_mtimes[cache_key] = mtime
                continue

            scenarios = []
            mod_name = None
            # 1. Try the workshop meta JSON first (gives us the publisher's
            #    display names + player counts when populated).
            if meta_path:
                scenarios, mod_name = scenarios_from_meta(meta_path)
            # 2. Fall back to the .rdb scan when the meta has no scenarios
            #    (Linux dedi strips them) or when there's no meta at all
            #    (Bohemia's bundled vanilla addons).
            if not scenarios and rdb_path:
                if not mod_name:
                    mod_name = addon_name_from_gproj(addon_dir) or os.path.basename(addon_dir)
                source = "vanilla" if is_vanilla else mod_name
                scenarios = scenarios_from_rdb(rdb_path, source)
            # 3. Force-tag everything found in the server install dir as vanilla.
            if is_vanilla:
                for s in scenarios:
                    s["source"] = "vanilla"
            # 4. Single-scenario mods are usually named after their scenario.
            #    The .rdb fallback only knows the filename (e.g.
            #    "MontfordFortress"), but the workshop name is the friendly
            #    one ("Fortress"). When a mod publishes exactly one scenario
            #    and we have an addon display name, prefer that — unless an
            #    explicit override is already in place.
            if len(scenarios) == 1 and not is_vanilla and mod_name:
                if scenarios[0]["id"] not in SCENARIO_NAME_OVERRIDES:
                    scenarios[0]["name"] = mod_name
            # 5. Apply our curated friendly-name overrides (mainly RHS).
            for s in scenarios:
                apply_name_override(s)

            if scenarios:
                fresh_mods[cache_key] = scenarios
            fresh_mtimes[cache_key] = mtime

    _scan_cache_save(server, fresh_mods, fresh_mtimes)

    flat = _flatten(fresh_mods)
    diag["addons_scanned"] = addons_scanned
    diag["mods_with_scenarios"] = len(fresh_mods)
    diag["scenarios_total"] = len(flat)
    # Back-compat fields the old UI knew about
    diag["workshop_dir"] = "; ".join(p for p, _ in candidate_addon_roots(server)) or None
    diag["metas_found"]  = addons_scanned
    return flat, diag


def discover_mod_scenarios(server, force_rescan=False):
    """Return (scenarios, diag).
       Lock-protected so concurrent /api/status polls or rescan clicks can't
       launch overlapping scans.  Non-rescan callers get the cached result
       without doing any disk I/O if a scan is already in progress."""
    if not force_rescan:
        # Cheap path: just read the on-disk cache.
        cache_mods, _mtimes = _scan_cache_load(server)
        if cache_mods:
            flat = _flatten(cache_mods)
            diag = {"workshop_dir": None, "paks_found": len(cache_mods),
                    "scenarios_total": len(flat), "from_cache": True}
            return flat, diag

    if not _SCAN_LOCK.acquire(blocking=force_rescan):
        # Scan in progress and we don't want to block — return whatever we have.
        last = _last_scan.get(server.id) or {"scenarios": [], "diag": None}
        return last["scenarios"], (last["diag"] or {"busy": True})
    try:
        scenarios, diag = _discover_locked(server, force_rescan)
        _remember(server, scenarios, diag)
        return scenarios, diag
    finally:
        _SCAN_LOCK.release()


def refresh_scenarios(server):
    """Rescan the server's addon folders, re-reading only the ones that
    changed. Used after a mod is removed, so its scenarios leave the list."""
    with _SCAN_LOCK:
        _remember(server, *_discover_locked(server, False))


def cached_scenarios(server):
    """Cheap read for the status endpoint — never triggers a fresh scan."""
    cache_mods, _mtimes = _scan_cache_load(server)
    return _flatten(cache_mods)


def _merge_with_vanilla(discovered):
    """Vanilla list + `discovered`, deduped by id (vanilla wins for naming)."""
    by_id = {}
    for s in VANILLA_SCENARIOS:
        by_id[s["id"]] = dict(s)
    for s in discovered:
        by_id.setdefault(s["id"], dict(s))
    out = list(by_id.values())
    out.sort(key=lambda s: (s["source"] != "vanilla", s["source"], s["name"]))
    return out


def all_scenarios(server, force_rescan=False):
    """Vanilla list + auto-discovered. Returns (list, diag)."""
    discovered, diag = discover_mod_scenarios(server, force_rescan=force_rescan)
    return _merge_with_vanilla(discovered), diag


def all_scenarios_cached(server):
    """Like all_scenarios() but never scans — used by the status hot path."""
    return _merge_with_vanilla(cached_scenarios(server))


def count_by_source(scenarios):
    return {"vanilla": sum(1 for m in scenarios if m.get("source") == "vanilla"),
            "from_mods": sum(1 for m in scenarios if m.get("source") != "vanilla")}


def get_map_name(server, cfg=None):
    """Display name of the configured scenario, or None if it isn't set."""
    try:
        if cfg is None:
            cfg = read_config(server)
        sid = cfg.get("game", {}).get("scenarioId", "")
        if not sid:
            return None
        # Consult the full merged list (vanilla + discovered, with overrides
        # already applied) so the dashboard tile matches the dropdown.
        for m in all_scenarios_cached(server):
            if m["id"] == sid:
                return m["name"]
        return sid.split("/")[-1].replace(".conf", "")
    except Exception:
        return None
