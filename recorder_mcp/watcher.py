"""Declarative watch & trigger automation engine for Roshi's Recorder MCP.

Monitors one or all connected Google Recorder accounts for:
- `recording_added`: A new recording appeared on `recorder.google.com` (e.g., field note captured on Pixel)
- `recording_updated`: Title, labels, or duration changed
- `recording_removed`: A previously seen recording disappeared from `recorder.google.com`
- `transcript_matched`: A newly added/updated recording's transcript or title matches keywords/regex

Supported actions:
- `sync`: Immediately archive `.m4a` + transcript + SHA-256 hash into the local vault
- `transcribe`: Sync and hand off to local GPU `roshi-transcription-mcp`
- `antigravity_task`: Spawn an Antigravity conversation via `ConversationService/CreateConversation`
- `command`: Run any shell/CLI/Codex/webhook script with redacted `RECORDER_*` env vars & template fields
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import subprocess
import threading
import time
import urllib.request
import uuid
from pathlib import Path
from typing import Any

from .client import RecorderClient
from .policy import DEFAULT_CONFIG_DIR, PrivacyPolicy
from .sync import download_single_recording, transcribe_vault_recording
from .vault import RecordingsVault
from .watch_delta import (
    atomic_write_json,
    build_default_probe_command,
    compute_delta_hash,
    default_delta_snapshot_path,
    diff_delta_snapshots,
    load_delta_snapshots,
    maybe_register_emissary_cadence,
    maybe_star_conversation,
    save_delta_snapshots,
    should_unstar_for_rule,
)

VALID_EVENTS = ("recording_added", "recording_updated", "recording_removed", "transcript_matched")
VALID_ACTIONS = ("sync", "transcribe", "antigravity_task", "command")


def _now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z")


def _atomic_write_json(path: Path, data: Any) -> None:
    atomic_write_json(path, data, indent=2, mode=0o600)


def _safe_format(template: str, values: dict[str, str]) -> str:
    class _DefaultDict(dict[str, str]):
        def __missing__(self, key: str) -> str:
            return "{" + key + "}"

    return template.format_map(_DefaultDict(values))


class RecorderWatchEngine:
    """Polls Google Recorder accounts, detects diffs, and fires declarative rules."""

    def __init__(
        self,
        client: RecorderClient,
        vault: RecordingsVault,
        policy: PrivacyPolicy,
        *,
        config_dir: Path | str | None = None,
    ) -> None:
        self.client = client
        self.vault = vault
        self.policy = policy
        env_dir = os.environ.get("RECORDER_MCP_CONFIG_DIR")
        base = Path(config_dir) if config_dir else (Path(env_dir) if env_dir else DEFAULT_CONFIG_DIR)
        self.config_dir = base
        self.rules_path = base / "watch_rules.json"
        self.state_path = base / "watch_state.json"

        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._poll_interval: float = 30.0
        self._last_poll_at: str = ""
        self._last_error: str = ""
        self._polls_completed: int = 0

    # ------------------------------------------------------------------
    # Rule Storage
    # ------------------------------------------------------------------

    def _load_rules(self) -> list[dict[str, Any]]:
        if not self.rules_path.exists():
            return []
        try:
            data = json.loads(self.rules_path.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except Exception:
            return []

    def _save_rules(self, rules: list[dict[str, Any]]) -> None:
        _atomic_write_json(self.rules_path, rules)

    def _load_state(self) -> dict[str, Any]:
        if not self.state_path.exists():
            return {"accounts": {}, "rule_cooldowns": {}, "recent_events": []}
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data.setdefault("accounts", {})
                data.setdefault("rule_cooldowns", {})
                data.setdefault("recent_events", [])
                return data
        except Exception:
            pass
        return {"accounts": {}, "rule_cooldowns": {}, "recent_events": []}

    def _save_state(self, state: dict[str, Any]) -> None:
        state["recent_events"] = state.get("recent_events", [])[-100:]
        _atomic_write_json(self.state_path, state)

    def list_rules(self) -> list[dict[str, Any]]:
        return self._load_rules()

    def add_rule(
        self,
        *,
        name: str,
        action: str,
        event_types: list[str] | None = None,
        account: str | None = None,
        title_contains: str | None = None,
        transcript_contains: str | None = None,
        regex: str | None = None,
        label: str | None = None,
        min_duration_seconds: float | None = None,
        max_duration_seconds: float | None = None,
        cooldown_seconds: float = 10.0,
        command: str | None = None,
        task_prompt: str | None = None,
        task_title: str | None = None,
        task_model: str = "flash",
        transcribe_profile: str = "dual",
        transcribe_precision: str = "auto",
        transcribe_include_whisper: bool = False,
        transcribe_device: str = "auto",
        transcribe_language: str | None = None,
        transcribe_label_style: str = "court_standard",
        enabled: bool = True,
        cadence: bool | dict[str, Any] = False,
        auto_star: bool = False,
        conversation_id: str | None = None,
    ) -> dict[str, Any]:
        if action not in VALID_ACTIONS:
            raise ValueError(f"Invalid action {action!r}. Must be one of {VALID_ACTIONS}.")
        ev_list = [e.strip() for e in (event_types or ["recording_added"]) if e.strip()]
        for e in ev_list:
            if e not in VALID_EVENTS:
                raise ValueError(f"Invalid event_type {e!r}. Must be one of {VALID_EVENTS}.")
        if regex:
            re.compile(regex)
        if action == "command" and not command:
            raise ValueError("action='command' requires `command`.")
        if action == "antigravity_task" and not task_prompt:
            raise ValueError("action='antigravity_task' requires `task_prompt`.")

        eff_name = name.strip() or f"watch-{action}"
        extra_args = ["--account", account.strip()] if account and account.strip() else []
        cadence_reg = maybe_register_emissary_cadence(
            cadence,
            channel="recorder",
            label="Google Recorder",
            account=account.strip() if account else "",
            rule_name=eff_name,
            default_probe_command=build_default_probe_command("recorder_mcp.cli", extra_args=extra_args),
        )
        star_meta: dict[str, Any] = {"enabled": False}
        if auto_star:
            s_res = maybe_star_conversation(conversation_id, starred=True)
            star_meta = {
                "enabled": True,
                "conversationId": str(s_res.get("conversation_id") or conversation_id or ""),
                "status": str(s_res.get("status") or ""),
                "wasAlreadyStarred": bool(s_res.get("was_already_starred", False)),
                "autoStarred": bool(s_res.get("changed", False)),
            }

        rule: dict[str, Any] = {
            "id": f"rule_{uuid.uuid4().hex[:10]}",
            "name": eff_name,
            "enabled": bool(enabled),
            "event_types": ev_list,
            "action": action,
            "account": account,
            "title_contains": title_contains,
            "transcript_contains": transcript_contains,
            "regex": regex,
            "label": label,
            "min_duration_seconds": min_duration_seconds,
            "max_duration_seconds": max_duration_seconds,
            "cooldown_seconds": max(0.0, float(cooldown_seconds)),
            "command": command,
            "task_prompt": task_prompt,
            "task_title": task_title,
            "task_model": task_model,
            "transcribe_profile": transcribe_profile,
            "transcribe_precision": transcribe_precision,
            "transcribe_include_whisper": bool(transcribe_include_whisper),
            "transcribe_device": transcribe_device,
            "transcribe_language": transcribe_language,
            "transcribe_label_style": transcribe_label_style,
            "created_at": _now_iso(),
        }
        if cadence:
            rule["cadence"] = cadence_reg
        if auto_star:
            rule["autoStar"] = star_meta
        with self._lock:
            rules = self._load_rules()
            rules.append(rule)
            self._save_rules(rules)
        return rule

    def toggle_rule(self, rule_id: str, enabled: bool) -> dict[str, Any]:
        unstar_cid = ""
        restar_cid = ""
        matched: dict[str, Any] | None = None
        with self._lock:
            rules = self._load_rules()
            for r in rules:
                if r.get("id") == rule_id:
                    r["enabled"] = bool(enabled)
                    matched = r
                    if not enabled:
                        unstar_cid = should_unstar_for_rule(rules, r, id_key="id")
                    else:
                        meta = r.get("autoStar") if isinstance(r.get("autoStar"), dict) else {}
                        if meta.get("enabled") and meta.get("conversationId"):
                            restar_cid = str(meta["conversationId"])
                    self._save_rules(rules)
                    break
        if matched is None:
            raise LookupError(f"Watch rule {rule_id!r} not found.")
        if unstar_cid:
            maybe_star_conversation(unstar_cid, starred=False)
            with self._lock:
                rules = self._load_rules()
                for r in rules:
                    if r.get("id") == matched.get("id") and isinstance(r.get("autoStar"), dict):
                        r["autoStar"]["status"] = "unstarred"
                        r["autoStar"]["autoStarred"] = False
                        matched = r
                        self._save_rules(rules)
                        break
        elif restar_cid:
            prior_status = str(
                (matched.get("autoStar") if isinstance(matched.get("autoStar"), dict) else {}).get("status") or ""
            )
            s_res = maybe_star_conversation(restar_cid, starred=True)
            if isinstance(matched.get("autoStar"), dict) and s_res.get("status") == "starred":
                with self._lock:
                    rules = self._load_rules()
                    for r in rules:
                        if r.get("id") == matched.get("id") and isinstance(r.get("autoStar"), dict):
                            r["autoStar"]["status"] = "starred"
                            if prior_status != "starred" or s_res.get("changed"):
                                r["autoStar"]["wasAlreadyStarred"] = bool(s_res.get("was_already_starred", False))
                                r["autoStar"]["autoStarred"] = bool(s_res.get("changed", False))
                            matched = r
                            self._save_rules(rules)
                            break
        return matched

    def delete_rule(self, rule_id: str) -> dict[str, Any]:
        unstar_cid = ""
        removed: dict[str, Any] | None = None
        kept: list[dict[str, Any]] = []
        with self._lock:
            rules = self._load_rules()
            for r in rules:
                if removed is None and r.get("id") == rule_id:
                    removed = r
                else:
                    kept.append(r)
            if removed is None:
                raise LookupError(f"Watch rule {rule_id!r} not found.")
            unstar_cid = should_unstar_for_rule(kept, removed, id_key="id")
            self._save_rules(kept)
        unstar_res = maybe_star_conversation(unstar_cid, starred=False) if unstar_cid else None
        out: dict[str, Any] = {"deleted": rule_id, "remaining": len(kept)}
        if unstar_res is not None:
            out["auto_unstar"] = unstar_res
        return out

    # ------------------------------------------------------------------
    # Cheap Metadata Signature Delta Probe (Emissary-Compatible)
    # ------------------------------------------------------------------

    def delta_probe(
        self,
        *,
        account: str | None = None,
        seed_if_empty: bool = False,
        update_snapshots: bool = True,
    ) -> dict[str, Any]:
        """Run a cheap recording-metadata signature delta probe (zero transcript fetches/syncs).

        Hashes `recording_id + title + duration_seconds + updated/created + labels + share_state`
        per non-ignored recording, skipping unchanged recordings, preserving prior snapshots on
        account errors or email mismatches, and returning Emissary-compatible JSON.
        """
        t0 = time.monotonic()
        now = _now_iso()
        errors: list[dict[str, Any]] = []
        accounts_checked: list[str] = []
        checked_items: list[str] = []
        skipped_items: list[str] = []
        changed_items: list[str] = []
        changed_events: list[dict[str, Any]] = []
        unseen_incoming: list[dict[str, Any]] = []
        unseen_ids: list[str] = []

        try:
            accounts_to_check = (
                [self.client.store.get_account(account)]
                if account
                else self.client.store.list_accounts()
            )
        except Exception as exc:
            return {
                "status": "error",
                "checked_at": now,
                "elapsed_seconds": round(time.monotonic() - t0, 3),
                "accounts_checked": [],
                "checked_items": [],
                "skipped_items": [],
                "changed_items": [],
                "changed_events": [],
                "unseen_incoming": [],
                "unseen_ids": [],
                "any_changed": False,
                "new_activity": False,
                "errors": [{"account": account or "", "error": f"{type(exc).__name__}: {str(exc)[:200]}"}],
            }

        if not accounts_to_check:
            return {
                "status": "error",
                "checked_at": now,
                "elapsed_seconds": round(time.monotonic() - t0, 3),
                "accounts_checked": [],
                "checked_items": [],
                "skipped_items": [],
                "changed_items": [],
                "changed_events": [],
                "unseen_incoming": [],
                "unseen_ids": [],
                "any_changed": False,
                "new_activity": False,
                "errors": [{"account": account or "", "error": "No Google Recorder accounts connected."}],
            }

        from .auth import expected_email_for_profile, is_account_email_mismatch

        for profile in accounts_to_check:
            if self.policy.is_account_ignored(profile.alias) or self.policy.is_account_ignored(profile.email):
                continue

            if is_account_email_mismatch(profile, profile.email):
                expected = expected_email_for_profile(profile)
                errors.append(
                    {
                        "account": profile.alias,
                        "error": (
                            f"Account email mismatch: stored session is {profile.email!r}, "
                            f"expected {expected!r}. Preserving prior snapshot."
                        ),
                    }
                )
                continue

            try:
                cloud = self.client.list_recordings(account=profile.alias, fetch_all=True)
            except Exception as exc:
                errors.append(
                    {
                        "account": profile.alias,
                        "error": f"{type(exc).__name__}: {str(exc)[:200]}",
                    }
                )
                continue

            accounts_checked.append(profile.alias)
            cur_items: dict[str, dict[str, Any]] = {}
            for rec in cloud.get("recordings") or []:
                rid = str(rec.get("recording_id") or "").strip()
                if not rid:
                    continue
                title = str(rec.get("title") or "").strip()
                labels = sorted(str(x) for x in (rec.get("labels") or []))
                if self.policy.is_recording_ignored(
                    account=profile.alias,
                    recording_id=rid,
                    title=title,
                    labels=labels,
                ):
                    continue
                updated_val = str(
                    rec.get("updated_at") or rec.get("modified_at") or rec.get("created_at") or ""
                ).strip()
                sig_meta = {
                    "recording_id": rid,
                    "title": title,
                    "duration_seconds": round(float(rec.get("duration_seconds") or 0.0), 3),
                    "updated_at": updated_val,
                    "labels": labels,
                    "share_state": str(rec.get("share_state") or "private").strip(),
                }
                cur_items[rid] = {
                    "hash": compute_delta_hash(sig_meta),
                    "title": self.policy.redact_text(title),
                    "duration_seconds": sig_meta["duration_seconds"],
                    "updated_at": updated_val,
                    "labels": labels,
                    "share_state": sig_meta["share_state"],
                }

            snap_path = default_delta_snapshot_path(self.config_dir, profile.alias)
            is_first = not snap_path.is_file()
            prev_raw = load_delta_snapshots(snap_path)
            prev_items = prev_raw.get("items") if isinstance(prev_raw.get("items"), dict) else {}

            acct_hash = compute_delta_hash({rid: item["hash"] for rid, item in sorted(cur_items.items())})
            if is_first and seed_if_empty:
                for rid in sorted(cur_items.keys()):
                    item_key = f"{profile.alias}:{rid}"
                    checked_items.append(item_key)
                    skipped_items.append(item_key)
            else:
                diff = diff_delta_snapshots(prev_items, cur_items)
                for rid in diff["checked_items"]:
                    checked_items.append(f"{profile.alias}:{rid}")
                for rid in diff["skipped_items"]:
                    skipped_items.append(f"{profile.alias}:{rid}")
                for kind, rids in (
                    ("recording_added", diff["added"]),
                    ("recording_updated", diff["updated"]),
                    ("recording_removed", diff["removed"]),
                ):
                    for rid in rids:
                        item_key = f"{profile.alias}:{rid}"
                        changed_items.append(item_key)
                        meta = cur_items.get(rid) or prev_items.get(rid) or {}
                        changed_events.append(
                            {
                                "event_type": kind,
                                "account": profile.alias,
                                "recording_id": rid,
                                "title": self.policy.redact_text(str(meta.get("title") or "")),
                                "hash": str(meta.get("hash") or ""),
                            }
                        )
                        if kind in ("recording_added", "recording_updated"):
                            unseen_ids.append(item_key)
                            unseen_incoming.append(
                                {
                                    "account": profile.alias,
                                    "recording_id": rid,
                                    "event_type": kind,
                                    "title": self.policy.redact_text(str(meta.get("title") or ""))[:220],
                                    "duration_seconds": meta.get("duration_seconds", 0.0),
                                    "updated_at": str(meta.get("updated_at") or ""),
                                    "hash": str(meta.get("hash") or ""),
                                }
                            )

            if update_snapshots:
                save_delta_snapshots(
                    snap_path,
                    {
                        "version": 1,
                        "account": profile.alias,
                        "account_hash": acct_hash,
                        "updated_at": now,
                        "items": cur_items,
                    },
                )

        elapsed = round(time.monotonic() - t0, 3)
        self._last_poll_at = now
        any_changed = bool(changed_items)
        status = "ok" if not errors else ("partial_error" if accounts_checked else "error")
        return {
            "status": status,
            "checked_at": now,
            "elapsed_seconds": elapsed,
            "accounts_checked": accounts_checked,
            "checked_items": checked_items,
            "skipped_items": skipped_items,
            "changed_items": changed_items,
            "changed_events": changed_events,
            "unseen_incoming": unseen_incoming,
            "unseen_ids": unseen_ids,
            "any_changed": any_changed,
            "new_activity": any_changed,
            "errors": errors,
        }

    # ------------------------------------------------------------------
    # Diff Detection & Rule Evaluation
    # ------------------------------------------------------------------

    def check_changes(
        self,
        *,
        account: str | None = None,
        seed_if_empty: bool = False,
        update_state: bool = True,
    ) -> dict[str, Any]:
        """Compare live Google Recorder recordings against last snapshot to emit events."""
        state = self._load_state()
        accounts_to_check = (
            [self.client.store.get_account(account)]
            if account
            else self.client.store.list_accounts()
        )
        if not accounts_to_check:
            raise LookupError("No Google Recorder accounts connected.")

        from .auth import expected_email_for_profile, is_account_email_mismatch

        events: list[dict[str, Any]] = []
        account_errors: dict[str, str] = {}
        checked_aliases: list[str] = []
        now = _now_iso()

        for profile in accounts_to_check:
            if self.policy.is_account_ignored(profile.alias) or self.policy.is_account_ignored(profile.email):
                continue

            if is_account_email_mismatch(profile, profile.email):
                expected = expected_email_for_profile(profile)
                account_errors[profile.alias] = (
                    f"Account email mismatch: stored session is {profile.email!r}, expected {expected!r}. "
                    "Skipping poll to protect vault integrity; reconnect this account."
                )
                continue

            try:
                cloud = self.client.list_recordings(account=profile.alias, fetch_all=True)
            except Exception as exc:
                account_errors[profile.alias] = f"{type(exc).__name__}: {str(exc)[:200]}"
                continue

            checked_aliases.append(profile.alias)
            current_map: dict[str, dict[str, Any]] = {}
            for rec in cloud["recordings"]:
                rid = rec.get("recording_id")
                if not rid:
                    continue
                if self.policy.is_recording_ignored(
                    account=profile.alias,
                    recording_id=rid,
                    title=rec.get("title", ""),
                    labels=rec.get("labels", []),
                ):
                    continue
                current_map[rid] = {
                    "recording_id": rid,
                    "title": rec.get("title", ""),
                    "created_at": rec.get("created_at", ""),
                    "duration_seconds": rec.get("duration_seconds", 0.0),
                    "labels": sorted(rec.get("labels", [])),
                    "share_state": rec.get("share_state", "private"),
                    "url": rec.get("url", ""),
                }

            prev_map: dict[str, dict[str, Any]] = state["accounts"].get(profile.alias, {})
            is_first_snapshot = profile.alias not in state["accounts"]

            if is_first_snapshot and seed_if_empty:
                if update_state:
                    state["accounts"][profile.alias] = current_map
                continue

            # Detect added & updated recordings
            for rid, cur in current_map.items():
                if rid not in prev_map:
                    events.append(
                        {
                            "event_type": "recording_added",
                            "account": profile.alias,
                            "account_email": profile.email,
                            "detected_at": now,
                            "recording": cur,
                        }
                    )
                else:
                    prev = prev_map[rid]
                    changed_fields = [
                        k for k in ("title", "labels", "duration_seconds", "share_state")
                        if prev.get(k) != cur.get(k)
                    ]
                    if changed_fields:
                        events.append(
                            {
                                "event_type": "recording_updated",
                                "account": profile.alias,
                                "account_email": profile.email,
                                "detected_at": now,
                                "changed_fields": changed_fields,
                                "recording": cur,
                                "previous": prev,
                            }
                        )

            # Detect removed recordings (preserve local vault copy!)
            for rid, prev in prev_map.items():
                if rid not in current_map:
                    self.vault.mark_deleted_remotely(rid)
                    events.append(
                        {
                            "event_type": "recording_removed",
                            "account": profile.alias,
                            "account_email": profile.email,
                            "detected_at": now,
                            "recording": prev,
                        }
                    )

            if update_state:
                state["accounts"][profile.alias] = current_map

        if update_state:
            state["recent_events"].extend(events)
            self._save_state(state)

        return {
            "checked_at": now,
            "accounts_checked": checked_aliases,
            "account_errors": account_errors,
            "event_count": len(events),
            "events": events,
        }

    def _rule_matches(
        self,
        rule: dict[str, Any],
        event: dict[str, Any],
        transcript_text: str,
    ) -> bool:
        if not rule.get("enabled", True):
            return False
        ev_type = event["event_type"]
        rule_events = rule.get("event_types", [])
        if ev_type not in rule_events and not (
            "transcript_matched" in rule_events and ev_type in ("recording_added", "recording_updated")
        ):
            return False
        if rule.get("account"):
            acct = str(rule["account"]).strip().lower()
            if acct not in (
                str(event.get("account", "")).lower(),
                str(event.get("account_email", "")).lower(),
            ):
                return False

        rec = event.get("recording", {})
        dur = float(rec.get("duration_seconds") or 0.0)
        if rule.get("min_duration_seconds") is not None and dur < float(rule["min_duration_seconds"]):
            return False
        if rule.get("max_duration_seconds") is not None and dur > float(rule["max_duration_seconds"]):
            return False
        if rule.get("label"):
            lbls = [x.lower() for x in (rec.get("labels") or [])]
            if str(rule["label"]).strip().lower() not in lbls:
                return False
        if rule.get("title_contains"):
            if str(rule["title_contains"]).lower() not in str(rec.get("title", "")).lower():
                return False
        if rule.get("transcript_contains"):
            if str(rule["transcript_contains"]).lower() not in transcript_text.lower():
                return False
        if rule.get("regex"):
            haystack = f"{rec.get('title', '')}\n{transcript_text}"
            if not re.search(str(rule["regex"]), haystack, re.IGNORECASE):
                return False
        return True

    def _execute_action(
        self,
        rule: dict[str, Any],
        event: dict[str, Any],
        transcript_text: str,
        *,
        dry_run: bool,
    ) -> dict[str, Any]:
        rec = event.get("recording", {})
        rid = str(rec.get("recording_id", ""))
        acct = str(event.get("account", ""))
        red_title = self.policy.redact_text(str(rec.get("title", "")))
        red_transcript = self.policy.redact_text(transcript_text)
        snippet = red_transcript[:600]

        vault_row = self.vault.get_recording_raw(rid)
        audio_path = vault_row.get("audio_path", "") if vault_row else ""

        template_vars = {
            "recording_id": rid,
            "title": red_title,
            "account": acct,
            "event_type": event["event_type"],
            "created_at": str(rec.get("created_at", "")),
            "duration_seconds": str(rec.get("duration_seconds", 0)),
            "url": str(rec.get("url", "")),
            "audio_path": audio_path,
            "transcript_snippet": snippet,
        }

        action = rule["action"]
        if dry_run:
            return {"rule_id": rule["id"], "action": action, "dry_run": True, "vars": template_vars}

        if action == "sync":
            if event["event_type"] == "recording_removed":
                return {"rule_id": rule["id"], "action": action, "status": "preserved_local_copy"}
            res = download_single_recording(
                self.client, self.vault, self.policy, rid, account=acct, skip_existing=True
            )
            return {"rule_id": rule["id"], "action": action, "status": res["status"]}

        if action == "transcribe":
            if event["event_type"] == "recording_removed":
                return {"rule_id": rule["id"], "action": action, "status": "skipped_removed"}
            download_single_recording(
                self.client, self.vault, self.policy, rid, account=acct, skip_existing=True
            )
            tres = transcribe_vault_recording(
                self.vault,
                rid,
                profile=str(rule.get("transcribe_profile", "dual")),
                precision=str(rule.get("transcribe_precision", "auto")),
                include_whisper=bool(rule.get("transcribe_include_whisper", False)),
                device=str(rule.get("transcribe_device", "auto")),
                language=rule.get("transcribe_language"),
                label_style=str(rule.get("transcribe_label_style", "court_standard")),
            )
            return {"rule_id": rule["id"], "action": action, "result": tres}

        if action == "antigravity_task":
            ls_addr = os.environ.get("ANTIGRAVITY_LS_ADDRESS", "")
            csrf = os.environ.get("ANTIGRAVITY_CSRF_TOKEN", "")
            prompt_text = _safe_format(str(rule.get("task_prompt", "")), template_vars)
            title_text = _safe_format(
                str(rule.get("task_title") or f"Recorder: {red_title}"), template_vars
            )
            if not ls_addr:
                return {
                    "rule_id": rule["id"],
                    "action": action,
                    "status": "skipped_no_antigravity_ls",
                    "prompt": prompt_text,
                }
            payload = json.dumps(
                {
                    "title": title_text,
                    "model": rule.get("task_model", "flash"),
                    "tags": ["roshi-recorder-mcp", event["event_type"]],
                    "prompt": [{"text": prompt_text}],
                }
            ).encode("utf-8")
            req = urllib.request.Request(
                f"http://{ls_addr}/product.v1.ConversationService/CreateConversation",
                data=payload,
                headers={
                    "Content-Type": "application/json",
                    "Connect-Protocol-Version": "1",
                    "x-antigravity-csrf-token": csrf,
                },
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=15) as resp:
                body = json.loads(resp.read().decode("utf-8"))
            return {"rule_id": rule["id"], "action": action, "conversation": body}

        if action == "command":
            cmd_str = _safe_format(str(rule.get("command", "")), template_vars)
            env = dict(os.environ)
            for k, v in template_vars.items():
                env[f"RECORDER_{k.upper()}"] = v
            proc = subprocess.run(cmd_str, shell=True, capture_output=True, text=True, env=env, timeout=120)
            return {
                "rule_id": rule["id"],
                "action": action,
                "returncode": proc.returncode,
                "stdout": proc.stdout[:500],
                "stderr": proc.stderr[:500],
            }

        raise ValueError(f"Unsupported watch action: {action!r}")

    def run_once(
        self,
        *,
        account: str | None = None,
        dry_run: bool = False,
        seed_if_empty: bool = False,
    ) -> dict[str, Any]:
        """Run one poll cycle: detect changes, evaluate watch rules, and fire matching actions."""
        diff = self.check_changes(
            account=account,
            seed_if_empty=seed_if_empty,
            update_state=not dry_run,
        )
        rules = [r for r in self._load_rules() if r.get("enabled", True)]
        state = self._load_state()
        cooldowns: dict[str, float] = state.get("rule_cooldowns", {})
        triggered: list[dict[str, Any]] = []
        now_ts = time.time()

        need_transcript = any(
            r.get("transcript_contains") or r.get("regex") or "transcript_matched" in r.get("event_types", [])
            for r in rules
        )

        for event in diff["events"]:
            rec = event["recording"]
            rid = rec.get("recording_id", "")
            acct = event["account"]
            transcript_text = ""

            if need_transcript and event["event_type"] != "recording_removed":
                try:
                    t = self.client.get_transcription(rec.get("share_id") or rid, account=acct)
                    transcript_text = str(t.get("plain_text", ""))
                except Exception:
                    transcript_text = ""

            if self.policy.is_recording_ignored(
                account=acct,
                recording_id=rid,
                title=rec.get("title", ""),
                labels=rec.get("labels", []),
                transcript_text=transcript_text,
            ):
                continue

            for rule in rules:
                if not self._rule_matches(rule, event, transcript_text):
                    continue
                cd_key = f"{rule['id']}::{rid}"
                last_fired = float(cooldowns.get(cd_key, 0.0))
                if (now_ts - last_fired) < float(rule.get("cooldown_seconds", 0.0)):
                    continue
                try:
                    outcome = self._execute_action(rule, event, transcript_text, dry_run=dry_run)
                    triggered.append(outcome)
                    if not dry_run:
                        cooldowns[cd_key] = now_ts
                except Exception as exc:
                    triggered.append(
                        {"rule_id": rule["id"], "action": rule["action"], "error": str(exc)}
                    )

        if not dry_run:
            state["rule_cooldowns"] = cooldowns
            self._save_state(state)

        self._last_poll_at = _now_iso()
        self._polls_completed += 1
        return {
            **diff,
            "dry_run": dry_run,
            "active_rules": len(rules),
            "triggered_count": len(triggered),
            "triggered": triggered,
        }

    # ------------------------------------------------------------------
    # Background Daemon
    # ------------------------------------------------------------------

    def start(
        self,
        *,
        poll_interval_seconds: float = 30.0,
        account: str | None = None,
        initial_delay_seconds: float = 0.0,
    ) -> dict[str, Any]:
        if self._thread and self._thread.is_alive():
            return self.status()
        self._poll_interval = max(5.0, float(poll_interval_seconds))
        self._stop_event.clear()
        init_delay = max(0.0, float(initial_delay_seconds))

        def _loop() -> None:
            if init_delay > 0.0 and self._stop_event.wait(init_delay):
                return
            while not self._stop_event.is_set():
                try:
                    self.run_once(account=account, dry_run=False, seed_if_empty=True)
                    self._last_error = ""
                except Exception as exc:
                    self._last_error = str(exc)
                self._stop_event.wait(self._poll_interval)

        self._thread = threading.Thread(target=_loop, name="roshi-recorder-watcher", daemon=True)
        self._thread.start()
        return self.status()

    def stop(self) -> dict[str, Any]:
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=5.0)
        return self.status()

    def reset_state(self) -> dict[str, Any]:
        if self.state_path.exists():
            self.state_path.unlink()
        return {"status": "reset", "state_path": str(self.state_path)}

    def status(self) -> dict[str, Any]:
        state = self._load_state()
        return {
            "running": bool(self._thread and self._thread.is_alive()),
            "poll_interval_seconds": self._poll_interval,
            "polls_completed": self._polls_completed,
            "last_poll_at": self._last_poll_at,
            "last_error": self._last_error,
            "rule_count": len(self._load_rules()),
            "tracked_accounts": {
                acct: len(recs) for acct, recs in state.get("accounts", {}).items()
            },
            "recent_events_count": len(state.get("recent_events", [])),
            "rules_path": str(self.rules_path),
            "state_path": str(self.state_path),
        }
