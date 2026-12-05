"""Local privacy policy: strict ignore lists and text/metadata redaction for Roshi's Recorder MCP.

Stored per-user at ~/.roshi-recorder-mcp/privacy_policy.json (mode 0600 on POSIX).
Supports an optional CLI-only lock mode: while locked, MCP tools can still add
stricter protections but cannot remove ignore entries or weaken redaction rules.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

DEFAULT_CONFIG_DIR = Path.home() / ".roshi-recorder-mcp"
DEFAULT_POLICY_PATH = DEFAULT_CONFIG_DIR / "privacy_policy.json"


def _luhn_valid(digits: str) -> bool:
    if not (13 <= len(digits) <= 19) or not digits.isdigit():
        return False
    total = 0
    parity = len(digits) % 2
    for idx, ch in enumerate(digits):
        val = int(ch)
        if idx % 2 == parity:
            val *= 2
            if val > 9:
                val -= 9
        total += val
    return total % 10 == 0


PRESET_PATTERNS: dict[str, tuple[re.Pattern[str], str]] = {
    "ssn": (
        re.compile(r"\b\d{3}-\d{2}-\d{4}\b"),
        "[REDACTED:SSN]",
    ),
    "credit_card": (
        re.compile(r"\b(?:\d[ -]*?){13,19}\b"),
        "[REDACTED:CARD]",
    ),
    "email": (
        re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
        "[REDACTED:EMAIL]",
    ),
    "phone": (
        re.compile(r"(?<!\w)(?:\+?1[-.\s]?)?(?:\(\d{3}\)|\d{3})[-.\s]?\d{3}[-.\s]?\d{4}(?!\w)"),
        "[REDACTED:PHONE]",
    ),
    "secrets": (
        re.compile(
            r"\b(?:sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|AIza[0-9A-Za-z_-]{35}|AKIA[0-9A-Z]{16}|xox[baprs]-[A-Za-z0-9-]{10,})\b"
        ),
        "[REDACTED:SECRET]",
    ),
    "bank_account": (
        re.compile(r"(?i)\b(?:routing|account|acct|iban)[\s#:=-]{1,4}[A-Z0-9-]{6,34}\b"),
        "[REDACTED:BANK]",
    ),
    "ipv4": (
        re.compile(
            r"\b(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)\b"
        ),
        "[REDACTED:IP]",
    ),
}

IGNORE_CATEGORIES = ("accounts", "recording_ids", "titles", "labels", "keywords", "regexes")


def _default_policy_dict() -> dict[str, Any]:
    return {
        "version": 1,
        "locked": False,
        "ignore": {
            "accounts": [],
            "recording_ids": [],
            "titles": [],
            "labels": [],
            "keywords": [],
            "regexes": [],
            "block_mutations": True,
        },
        "redaction": {
            "enabled": False,
            "presets": [],
            "custom_terms": [],
            "custom_regexes": [],
            "redact_filenames": True,
        },
    }


def _atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)
    if os.name != "nt":
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass


class PrivacyPolicy:
    """Enforces per-user ignore lists and text/metadata redaction rules."""

    def __init__(self, path: Path | str | None = None) -> None:
        env_path = os.environ.get("RECORDER_MCP_POLICY_PATH")
        self.path = Path(path) if path else (Path(env_path) if env_path else DEFAULT_POLICY_PATH)
        self._data: dict[str, Any] = _default_policy_dict()
        self.reload()

    def reload(self) -> dict[str, Any]:
        default = _default_policy_dict()
        if self.path.exists():
            try:
                loaded = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    default["locked"] = bool(loaded.get("locked", False))
                    if isinstance(loaded.get("ignore"), dict):
                        for cat in IGNORE_CATEGORIES:
                            vals = loaded["ignore"].get(cat, [])
                            if isinstance(vals, list):
                                default["ignore"][cat] = [str(v) for v in vals if str(v).strip()]
                        if "block_mutations" in loaded["ignore"]:
                            default["ignore"]["block_mutations"] = bool(loaded["ignore"]["block_mutations"])
                    if isinstance(loaded.get("redaction"), dict):
                        red = loaded["redaction"]
                        default["redaction"]["enabled"] = bool(red.get("enabled", False))
                        presets = red.get("presets", [])
                        if isinstance(presets, list):
                            default["redaction"]["presets"] = [
                                str(p) for p in presets if str(p) in PRESET_PATTERNS
                            ]
                        terms = red.get("custom_terms", [])
                        if isinstance(terms, list):
                            default["redaction"]["custom_terms"] = [
                                t for t in terms if isinstance(t, dict) and t.get("term")
                            ]
                        regexes = red.get("custom_regexes", [])
                        if isinstance(regexes, list):
                            default["redaction"]["custom_regexes"] = [
                                r for r in regexes if isinstance(r, dict) and r.get("pattern")
                            ]
                        if "redact_filenames" in red:
                            default["redaction"]["redact_filenames"] = bool(red["redact_filenames"])
            except Exception:
                pass
        self._data = default
        return self._data

    def save(self) -> None:
        _atomic_write_json(self.path, self._data)

    @property
    def locked(self) -> bool:
        return bool(self._data.get("locked", False))

    def to_dict(self) -> dict[str, Any]:
        return {
            "policy_path": str(self.path),
            "available_presets": sorted(PRESET_PATTERNS.keys()),
            **json.loads(json.dumps(self._data)),
        }

    def set_locked(self, locked: bool) -> dict[str, Any]:
        """Lock/unlock policy (intended for CLI administration)."""
        self._data["locked"] = bool(locked)
        self.save()
        return self.to_dict()

    # ------------------------------------------------------------------
    # Ignore List Management & Checks
    # ------------------------------------------------------------------

    def add_ignore(self, category: str, value: str) -> dict[str, Any]:
        if category not in IGNORE_CATEGORIES:
            raise ValueError(f"Invalid ignore category {category!r}. Expected one of {IGNORE_CATEGORIES}.")
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Ignore value cannot be empty.")
        if category == "regexes":
            re.compile(cleaned)  # validate regex syntax
        bucket: list[str] = self._data["ignore"][category]
        if cleaned not in bucket:
            bucket.append(cleaned)
            self.save()
        return self.to_dict()

    def remove_ignore(self, category: str, value: str, *, allow_unlock: bool = False) -> dict[str, Any]:
        if self.locked and not allow_unlock:
            raise PermissionError(
                "Privacy policy is locked. Unlock via CLI (`recorder-tool.ps1 policy unlock` or "
                "`roshi-recorder-cli policy unlock`) before removing ignore rules."
            )
        if category not in IGNORE_CATEGORIES:
            raise ValueError(f"Invalid ignore category {category!r}. Expected one of {IGNORE_CATEGORIES}.")
        bucket: list[str] = self._data["ignore"][category]
        cleaned = value.strip()
        self._data["ignore"][category] = [x for x in bucket if x != cleaned]
        self.save()
        return self.to_dict()

    def set_block_mutations(self, block: bool, *, allow_unlock: bool = False) -> dict[str, Any]:
        if self.locked and not block and not allow_unlock:
            raise PermissionError("Privacy policy is locked; cannot disable block_mutations from MCP.")
        self._data["ignore"]["block_mutations"] = bool(block)
        self.save()
        return self.to_dict()

    def is_account_ignored(self, account: str | None) -> bool:
        if not account:
            return False
        low = account.strip().lower()
        return any(item.strip().lower() == low for item in self._data["ignore"]["accounts"])

    def is_recording_ignored(
        self,
        *,
        account: str | None = None,
        recording_id: str | None = None,
        title: str | None = None,
        labels: list[str] | None = None,
        transcript_text: str | None = None,
    ) -> bool:
        ig = self._data["ignore"]
        if self.is_account_ignored(account):
            return True
        if recording_id:
            rid_low = recording_id.strip().lower()
            if any(x.strip().lower() == rid_low for x in ig["recording_ids"]):
                return True
        if title:
            title_low = title.lower()
            if any(t.lower() in title_low for t in ig["titles"]):
                return True
        if labels:
            label_set = {lbl.strip().lower() for lbl in labels}
            if any(lbl.strip().lower() in label_set for lbl in ig["labels"]):
                return True
        haystack = "\n".join(p for p in (title or "", transcript_text or "") if p)
        if haystack:
            hay_low = haystack.lower()
            if any(kw.lower() in hay_low for kw in ig["keywords"]):
                return True
            for pattern in ig["regexes"]:
                try:
                    if re.search(pattern, haystack, re.IGNORECASE):
                        return True
                except re.error:
                    continue
        return False

    def ensure_recording_allowed(
        self,
        *,
        account: str | None = None,
        recording_id: str | None = None,
        title: str | None = None,
        labels: list[str] | None = None,
        transcript_text: str | None = None,
        is_mutation: bool = False,
    ) -> None:
        if is_mutation and not self._data["ignore"].get("block_mutations", True):
            return
        if self.is_recording_ignored(
            account=account,
            recording_id=recording_id,
            title=title,
            labels=labels,
            transcript_text=transcript_text,
        ):
            raise PermissionError(
                f"Access denied by local privacy ignore policy for recording {recording_id or title or '(unnamed)'}."
            )

    # ------------------------------------------------------------------
    # Redaction Rules Management & Execution
    # ------------------------------------------------------------------

    def set_redaction_enabled(self, enabled: bool, *, allow_unlock: bool = False) -> dict[str, Any]:
        if self.locked and not enabled and not allow_unlock:
            raise PermissionError("Privacy policy is locked; cannot disable redaction from MCP.")
        self._data["redaction"]["enabled"] = bool(enabled)
        self.save()
        return self.to_dict()

    def enable_preset(self, preset: str) -> dict[str, Any]:
        if preset not in PRESET_PATTERNS:
            raise ValueError(f"Unknown preset {preset!r}. Available: {sorted(PRESET_PATTERNS.keys())}")
        presets: list[str] = self._data["redaction"]["presets"]
        if preset not in presets:
            presets.append(preset)
        self._data["redaction"]["enabled"] = True
        self.save()
        return self.to_dict()

    def disable_preset(self, preset: str, *, allow_unlock: bool = False) -> dict[str, Any]:
        if self.locked and not allow_unlock:
            raise PermissionError("Privacy policy is locked; cannot remove redaction presets from MCP.")
        self._data["redaction"]["presets"] = [
            p for p in self._data["redaction"]["presets"] if p != preset
        ]
        self.save()
        return self.to_dict()

    def add_custom_term(self, term: str, label: str = "REDACTED", case_sensitive: bool = False) -> dict[str, Any]:
        cleaned = term.strip()
        if not cleaned:
            raise ValueError("Custom redaction term cannot be empty.")
        tag = label.strip().upper().replace(" ", "_") or "REDACTED"
        entry = {"term": cleaned, "label": tag, "case_sensitive": bool(case_sensitive)}
        terms: list[dict[str, Any]] = self._data["redaction"]["custom_terms"]
        terms = [t for t in terms if t.get("term") != cleaned]
        terms.append(entry)
        self._data["redaction"]["custom_terms"] = terms
        self._data["redaction"]["enabled"] = True
        self.save()
        return self.to_dict()

    def remove_custom_term(self, term: str, *, allow_unlock: bool = False) -> dict[str, Any]:
        if self.locked and not allow_unlock:
            raise PermissionError("Privacy policy is locked; cannot remove custom terms from MCP.")
        self._data["redaction"]["custom_terms"] = [
            t for t in self._data["redaction"]["custom_terms"] if t.get("term") != term
        ]
        self.save()
        return self.to_dict()

    def add_custom_regex(self, pattern: str, label: str = "REDACTED") -> dict[str, Any]:
        re.compile(pattern)
        tag = label.strip().upper().replace(" ", "_") or "REDACTED"
        regexes: list[dict[str, Any]] = self._data["redaction"]["custom_regexes"]
        regexes = [r for r in regexes if r.get("pattern") != pattern]
        regexes.append({"pattern": pattern, "label": tag})
        self._data["redaction"]["custom_regexes"] = regexes
        self._data["redaction"]["enabled"] = True
        self.save()
        return self.to_dict()

    def remove_custom_regex(self, pattern: str, *, allow_unlock: bool = False) -> dict[str, Any]:
        if self.locked and not allow_unlock:
            raise PermissionError("Privacy policy is locked; cannot remove custom regexes from MCP.")
        self._data["redaction"]["custom_regexes"] = [
            r for r in self._data["redaction"]["custom_regexes"] if r.get("pattern") != pattern
        ]
        self.save()
        return self.to_dict()

    def redact_text(self, text: str | None) -> str:
        if not text:
            return ""
        red = self._data["redaction"]
        if not red.get("enabled", False):
            return text
        out = text
        for preset in red.get("presets", []):
            spec = PRESET_PATTERNS.get(preset)
            if not spec:
                continue
            rx, repl = spec
            if preset == "credit_card":
                def _cc_sub(m: re.Match[str], _repl: str = repl) -> str:
                    raw = m.group(0)
                    digits = re.sub(r"\D", "", raw)
                    return _repl if _luhn_valid(digits) else raw
                out = rx.sub(_cc_sub, out)
            else:
                out = rx.sub(repl, out)
        for item in red.get("custom_terms", []):
            term = item.get("term", "")
            if not term:
                continue
            label = item.get("label", "REDACTED")
            flags = 0 if item.get("case_sensitive") else re.IGNORECASE
            out = re.sub(re.escape(term), f"[REDACTED:{label}]", out, flags=flags)
        for item in red.get("custom_regexes", []):
            pat = item.get("pattern", "")
            if not pat:
                continue
            label = item.get("label", "REDACTED")
            try:
                out = re.sub(pat, f"[REDACTED:{label}]", out, flags=re.IGNORECASE)
            except re.error:
                continue
        return out

    def redact_recording_dict(self, rec: dict[str, Any]) -> dict[str, Any]:
        """Return a redacted shallow copy of a recording metadata dictionary."""
        if not self._data["redaction"].get("enabled", False):
            return dict(rec)
        copy = dict(rec)
        for field in ("title", "location", "snippet", "transcript_text", "notes"):
            if isinstance(copy.get(field), str):
                copy[field] = self.redact_text(copy[field])
        if isinstance(copy.get("speakers"), dict):
            copy["speakers"] = {
                str(k): self.redact_text(str(v)) for k, v in copy["speakers"].items()
            }
        return copy
