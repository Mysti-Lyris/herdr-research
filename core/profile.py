#!/usr/bin/env python3
"""Machine profile loader + dsh-remote mirror/binding inspector & AutoDL switching support."""

from __future__ import annotations

import json
import os
import pathlib
from typing import Any


DEFAULT_V2_ROOT = pathlib.Path.home() / ".herdr-research-v2"


def default_profile() -> dict[str, Any]:
    return {
        "schema_version": 2,
        "workstation": {
            "name": os.environ.get("COMPUTERNAME") or "workstation",
            "os": "windows" if os.name == "nt" else "posix",
            "role": "control_node",
            "max_concurrent_panes": 5,
            "shared_asset_store": "",
        },
        "fish_backend": {
            "mode": "dsh_remote",  # "dsh_remote" | "local"
            "backend_id": "autodl_active",
            "exclusive_lock": True,
            "heartbeat_stale_sec": 300,
            "dsh_remote": {
                "alias": "",
                "host": "",
                "port": 22,
                "username": "root",
                "remote_path": "/root/autodl-tmp",
                "gpu_spec": "AutoDL GPU",
                "local_mirror_dir": "",
            },
        },
        "dragon_backend": {
            "mode": "local_cpu_audit",  # "local_cpu_audit" | "local_gpu" | "remote_ssh"
            "backend_id": "local_cpu",
        },
    }


def profile_path(v2_root: pathlib.Path | None = None, project: pathlib.Path | None = None) -> pathlib.Path:
    if project is not None:
        proj_override = project / ".synapse" / "machine_profile.json"
        if proj_override.exists():
            return proj_override
    root = v2_root or pathlib.Path(os.environ.get("HERDR_V2_ROOT") or DEFAULT_V2_ROOT)
    return root / "machine_profile.json"


def load_machine_profile(v2_root: pathlib.Path | None = None, project: pathlib.Path | None = None) -> dict[str, Any]:
    """Load machine profile JSON (zero external YAML deps required at runtime)."""
    base = default_profile()
    p = profile_path(v2_root=v2_root, project=project)
    if p.exists():
        try:
            loaded = json.loads(p.read_text(encoding="utf-8"))
            for k, v in loaded.items():
                if isinstance(v, dict) and isinstance(base.get(k), dict):
                    merged = dict(base[k])
                    merged.update(v)
                    base[k] = merged
                else:
                    base[k] = v
        except Exception:
            pass
    return base


def save_machine_profile(profile: dict[str, Any], target_path: pathlib.Path) -> pathlib.Path:
    target_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = target_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(profile, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(target_path)
    return target_path


def inspect_dsh_remote_binding(workdir: pathlib.Path, dsh_home: pathlib.Path | None = None) -> dict[str, Any]:
    """Inspect a local mirror workspace's `.dsh-remote-meta.json` binding (read-only, never reads credentials).

    Mirrors dsh-remote/lib/binding.js resolution semantics:
    - Resolves symlinks/junctions via pathlib.Path.resolve()
    - Looks for `.dsh-remote-meta.json` in `workdir` or its parents up to `$DSH_HOME/remote-workspaces`
    """
    resolved = workdir.resolve()
    candidates = [workdir, resolved]
    if dsh_home:
        rw_root = (dsh_home / "remote-workspaces").resolve()
    else:
        rw_root = None

    checked: set[str] = set()
    for start in candidates:
        cur = start
        for _ in range(6):
            key = str(cur).lower() if os.name == "nt" else str(cur)
            if key in checked:
                break
            checked.add(key)
            meta_file = cur / ".dsh-remote-meta.json"
            if meta_file.is_file():
                try:
                    meta = json.loads(meta_file.read_text(encoding="utf-8"))
                except Exception as exc:
                    return {
                        "bound": False,
                        "mirror_dir": str(cur),
                        "error": f"unparsable .dsh-remote-meta.json: {exc}",
                    }
                host = str(meta.get("host") or "").strip()
                if not host:
                    return {
                        "bound": False,
                        "mirror_dir": str(cur),
                        "error": ".dsh-remote-meta.json missing host",
                    }
                under_registry = False
                if rw_root is not None:
                    try:
                        cur.resolve().relative_to(rw_root)
                        under_registry = True
                    except ValueError:
                        under_registry = False
                return {
                    "bound": True,
                    "mirror_dir": str(cur),
                    "resolved_mirror_dir": str(cur.resolve()),
                    "under_dsh_registry": under_registry,
                    "host": host,
                    "port": int(meta.get("port") or 22),
                    "username": str(meta.get("username") or "root"),
                    "alias": str(meta.get("alias") or ""),
                    "remote_path": str(meta.get("remotePath") or ""),
                    "pool_key": f"{meta.get('username') or 'root'}@{host}:{int(meta.get('port') or 22)}",
                }
            if cur.parent == cur:
                break
            cur = cur.parent

    return {
        "bound": False,
        "mirror_dir": str(workdir),
        "resolved_mirror_dir": str(resolved),
        "error": "No .dsh-remote-meta.json found for workdir",
    }


def update_dsh_remote_meta(
    mirror_dir: pathlib.Path,
    *,
    host: str,
    port: int,
    username: str = "root",
    remote_path: str | None = None,
    alias: str | None = None,
) -> dict[str, Any]:
    """Update `.dsh-remote-meta.json` in place when switching AutoDL instance while keeping local mirror path stable."""
    meta_path = mirror_dir / ".dsh-remote-meta.json"
    existing: dict[str, Any] = {}
    if meta_path.is_file():
        try:
            existing = json.loads(meta_path.read_text(encoding="utf-8"))
        except Exception:
            existing = {}

    updated = dict(existing)
    updated["host"] = host
    updated["port"] = int(port)
    updated["username"] = username
    if remote_path is not None:
        updated["remotePath"] = remote_path
    if alias is not None:
        updated["alias"] = alias

    mirror_dir.mkdir(parents=True, exist_ok=True)
    tmp = meta_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(updated, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(meta_path)
    return updated
