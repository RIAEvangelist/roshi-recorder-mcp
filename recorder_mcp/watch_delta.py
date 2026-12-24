"""Pure-stdlib, Zero-PII delta-probe, Emissary cadence registration, and conversation auto-star helpers.

Shared architecture with Roshi's Google Chat MCP Phase 1 blueprint:
- Canonical JSON SHA-256 delta hashing & snapshot diffing so unchanged items skip heavy fetches/syncs.
- Atomic JSON persistence (0o600 on POSIX) preserving prior snapshots whenever a probe errors.
- Optional adaptive burst channel registration with `roshi-emissary-mcp`
  (`https://roshi.emissary.local/api/v1/cadence/channel`) — degrades gracefully offline.
- Optional Antigravity conversation auto-star & refcounted auto-unstar via local loopback
  `ConversationService/GetConversation` + `UpdateConversation` — preserves pre-existing stars.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import urllib.request
from pathlib import Path
from typing import Any, Iterable

from .roshi_ecosystem import register_emissary_cadence_channel

DEFAULT_BURST_OFFSETS: list[int] = [60 * i for i in range(1, 11)] + [900, 1200, 3000]
DEFAULT_BASELINE_SECONDS: int = 3600
DEFAULT_MIN_DELAY_SECONDS: int = 15
DEFAULT_PROBE_TIMEOUT_SECONDS: int = 90


def atomic_write_json(path: Path | str, data: Any, *, indent: int = 2, mode: int = 0o600) -> Path:
    """Atomically write JSON to `path` via a temp sibling file."""
    target = Path(path).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=indent, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, target)
    if os.name != "nt":
        try:
            os.chmod(target, mode)
        except OSError:
            pass
    return target


def default_delta_snapshot_path(
    state_dir: Path | str,
    scope: str = "default",
    *,
    prefix: str = "delta_probe_snapshots",
) -> Path:
    safe_scope = re.sub(r"[^A-Za-z0-9._-]+", "_", str(scope or "default").strip()).strip("_") or "default"
    return Path(state_dir).expanduser() / f"{prefix}_{safe_scope}.json"


def load_delta_snapshots(path: Path | str) -> dict[str, Any]:
    """Load persisted delta snapshot JSON safely, returning `{}` when absent or corrupt."""
    target = Path(path).expanduser()
    if not target.is_file():
        return {}
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            return raw
    except Exception:
        pass
    return {}


def save_delta_snapshots(path: Path | str, snapshots: dict[str, Any]) -> Path:
    """Persist delta snapshots atomically with private file permissions on POSIX."""
    return atomic_write_json(path, snapshots, indent=2, mode=0o600)


def compute_delta_hash(payload: Any) -> str:
    """Compute a stable 16-hex SHA-256 delta hash over a canonical JSON representation or string."""
    if isinstance(payload, (dict, list, tuple)):
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    else:
        canonical = re.sub(r"\s+", " ", str(payload or "")).strip()
    return hashlib.sha256(canonical.encode("utf-8", errors="ignore")).hexdigest()[:16]


def diff_delta_snapshots(
    prev_items: dict[str, dict[str, Any]],
    current_items: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Diff two `{key: {"hash": "...", ...}}` maps into added/updated/removed/unchanged buckets."""
    prev = prev_items if isinstance(prev_items, dict) else {}
    cur = current_items if isinstance(current_items, dict) else {}

    added: list[str] = []
    updated: list[str] = []
    removed: list[str] = []
    unchanged: list[str] = []

    for key in sorted(cur.keys()):
        if key not in prev:
            added.append(key)
        elif str((prev.get(key) or {}).get("hash") or "") != str((cur.get(key) or {}).get("hash") or ""):
            updated.append(key)
        else:
            unchanged.append(key)

    for key in sorted(prev.keys()):
        if key not in cur:
            removed.append(key)

    changed_items = added + updated + removed
    checked_items = sorted(cur.keys())
    return {
        "added": added,
        "updated": updated,
        "removed": removed,
        "unchanged": unchanged,
        "checked_items": checked_items,
        "skipped_items": unchanged,
        "changed_items": changed_items,
        "any_changed": bool(changed_items),
    }


def build_default_probe_command(
    module: str,
    *,
    extra_args: Iterable[str] = (),
) -> list[str]:
    """Build the default Emissary subprocess probe command for `<module> watch probe`."""
    cmd = [sys.executable, "-m", str(module).strip(), "watch", "probe"]
    for arg in extra_args:
        s = str(arg or "").strip()
        if s:
            cmd.append(s)
    return cmd


def maybe_register_emissary_cadence(
    cadence_spec: bool | dict[str, Any] | None,
    *,
    channel: str,
    label: str = "",
    account: str = "",
    rule_name: str = "",
    default_probe_command: list[str] | None = None,
) -> dict[str, Any]:
    """Optionally register an adaptive burst channel in `roshi-emissary-mcp` for a watch rule."""
    if not cadence_spec:
        return {"requested": False, "registered": False}

    cfg: dict[str, Any] = dict(cadence_spec) if isinstance(cadence_spec, dict) else {}
    eff_channel = str(cfg.get("channel") or channel).strip().lower() or channel
    base_label = label or eff_channel.title()
    eff_label = str(cfg.get("label") or (f"{base_label} ({rule_name})" if rule_name else base_label)).strip()
    offsets = cfg.get("burst_offsets")
    if offsets is None:
        burst_offsets = list(DEFAULT_BURST_OFFSETS)
    else:
        burst_offsets = [int(x) for x in offsets if int(x) > 0]
    baseline_seconds = int(cfg.get("baseline_seconds") or DEFAULT_BASELINE_SECONDS)
    min_delay_seconds = int(cfg.get("min_delay_seconds") or DEFAULT_MIN_DELAY_SECONDS)
    probe_timeout_seconds = (
        int(cfg["probe_timeout_seconds"])
        if cfg.get("probe_timeout_seconds") is not None
        else DEFAULT_PROBE_TIMEOUT_SECONDS
    )
    raw_cmd = cfg.get("probe_command")
    if raw_cmd is None:
        probe_command = list(default_probe_command or [])
    elif isinstance(raw_cmd, list):
        probe_command = [str(x) for x in raw_cmd if str(x).strip()]
    else:
        probe_command = []

    res = register_emissary_cadence_channel(
        channel=eff_channel,
        label=eff_label,
        account=str(account or cfg.get("account") or ""),
        burst_offsets=burst_offsets,
        baseline_seconds=baseline_seconds,
        min_delay_seconds=min_delay_seconds,
        enabled=bool(cfg.get("enabled", True)),
        probe_command=probe_command,
        probe_timeout_seconds=probe_timeout_seconds,
    )
    return {
        "requested": True,
        "channel": eff_channel,
        "baseline_seconds": baseline_seconds,
        "burst_offsets": burst_offsets,
        "min_delay_seconds": min_delay_seconds,
        "probe_command": probe_command,
        **res,
    }


def _call_conversation_service(
    method: str,
    payload: dict[str, Any],
    *,
    ls_address: str = "",
    csrf_token: str = "",
) -> dict[str, Any] | None:
    addr = (ls_address or os.environ.get("ANTIGRAVITY_LS_ADDRESS") or "").strip()
    csrf = (csrf_token or os.environ.get("ANTIGRAVITY_CSRF_TOKEN") or "").strip()
    if not addr or not csrf:
        return None
    host = addr.split(":", 1)[0].strip().lower()
    if host not in ("127.0.0.1", "localhost", "::1", "[::1]"):
        return None
    url = f"http://{addr}/product.v1.ConversationService/{method}"
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Connect-Protocol-Version": "1",
            "x-antigravity-csrf-token": csrf,
        },
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(req, timeout=5.0) as resp:
        return json.loads(resp.read().decode("utf-8"))


def maybe_star_conversation(
    conversation_id: str | None = None,
    *,
    starred: bool = True,
    ls_address: str = "",
    csrf_token: str = "",
) -> dict[str, Any]:
    """Star or unstar an Antigravity conversation via `ConversationService/UpdateConversation`.

    Degrades gracefully outside Antigravity (`status='skipped'`). When starring, preserves
    `was_already_starred` so disabling/deleting a rule never clobbers a user-set star.
    """
    cid = str(conversation_id or os.environ.get("ANTIGRAVITY_CONVERSATION_ID") or "").strip()
    if not cid:
        return {"status": "skipped", "reason": "missing_conversation_id"}
    try:
        if starred:
            current = _call_conversation_service(
                "GetConversation",
                {"conversationId": cid},
                ls_address=ls_address,
                csrf_token=csrf_token,
            )
            if current is None:
                return {"status": "skipped", "reason": "no_ls_env", "conversation_id": cid}
            was_starred = bool((current.get("annotations") or {}).get("starred"))
            if not was_starred:
                _call_conversation_service(
                    "UpdateConversation",
                    {"conversationId": cid, "annotations": {"starred": True}},
                    ls_address=ls_address,
                    csrf_token=csrf_token,
                )
            return {
                "status": "starred",
                "conversation_id": cid,
                "was_already_starred": was_starred,
                "changed": not was_starred,
            }

        res = _call_conversation_service(
            "UpdateConversation",
            {"conversationId": cid, "annotations": {"starred": False}},
            ls_address=ls_address,
            csrf_token=csrf_token,
        )
        if res is None:
            return {"status": "skipped", "reason": "no_ls_env", "conversation_id": cid}
        return {"status": "unstarred", "conversation_id": cid, "changed": True}
    except Exception as exc:
        return {"status": "error", "conversation_id": cid, "error": str(exc)}


def should_unstar_for_rule(
    rules: Iterable[dict[str, Any]],
    target: dict[str, Any],
    *,
    id_key: str = "id",
    enabled_key: str = "enabled",
    auto_star_key: str = "autoStar",
) -> str:
    """Return `conversation_id` if disabling/deleting `target` should safely unstar it.

    Refuses to unstar when:
    - `target` did not auto-star the conversation (`autoStarred` is False),
    - the conversation was already starred before the rule was added (`wasAlreadyStarred` is True), or
    - any other enabled rule still watches the same `conversationId`.
    """
    meta = target.get(auto_star_key) if isinstance(target.get(auto_star_key), dict) else {}
    if not meta.get("enabled") or not meta.get("autoStarred") or meta.get("wasAlreadyStarred"):
        return ""
    cid = str(meta.get("conversationId") or "").strip()
    if not cid:
        return ""
    target_id = target.get(id_key)
    for other in rules:
        if other.get(id_key) == target_id:
            continue
        if not other.get(enabled_key, True):
            continue
        ometa = other.get(auto_star_key) if isinstance(other.get(auto_star_key), dict) else {}
        if ometa.get("enabled") and str(ometa.get("conversationId") or "").strip() == cid:
            return ""
    return cid
