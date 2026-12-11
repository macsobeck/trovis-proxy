"""Atomic, permission-restricted profile persistence with secret redaction."""

from __future__ import annotations

import json
import os
import tempfile
import threading
from pathlib import Path
from typing import Any

from pydantic import SecretStr

from .config import ControllerProfile, GatewayConfig, ListenerSettings


def _preserve_legacy_sequence_window(payload: Any) -> None:
    """Fill omitted windows with the default used by existing 1.2.1 and 1.2.2 files."""
    if not isinstance(payload, dict) or not isinstance(profiles := payload.get("profiles"), list):
        return
    for profile in profiles:
        if not isinstance(profile, dict):
            continue
        timing = profile.setdefault("timing", {})
        if isinstance(timing, dict):
            timing.setdefault("client_burst_idle_s", 0.8)


def _drop_legacy_compatibility(payload: Any) -> bool:
    """Remove the retired FC01 settings from persisted or cached documents."""
    if not isinstance(payload, dict):
        return False
    profiles = payload.get("profiles")
    if not isinstance(profiles, list):
        return False
    changed = False
    for profile in profiles:
        if isinstance(profile, dict) and "compatibility" in profile:
            profile.pop("compatibility")
            changed = True
    return changed


def _drop_retired_buffering(payload: Any) -> bool:
    """Remove forwarding-buffer fields written by prerelease 1.2 builds."""
    if not isinstance(payload, dict):
        return False
    changed = False
    for field in ("disabled_request_policy", "buffer_retention_s"):
        if field in payload:
            payload.pop(field)
            changed = True
    return changed


def _profile_storage(profile: ControllerProfile) -> dict[str, Any]:
    payload = profile.model_dump(mode="json", exclude={"access_key"})
    payload["access_key"] = (
        profile.access_key.get_secret_value() if profile.access_key is not None else None
    )
    return payload


def public_profile(profile: ControllerProfile) -> dict[str, Any]:
    payload = profile.model_dump(mode="json", exclude={"access_key"})
    payload["access_key"] = ""
    payload["access_key_configured"] = bool(
        profile.access_key and profile.access_key.get_secret_value()
    )
    return payload


class ConfigStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.RLock()
        self._config = GatewayConfig()

    def load(self) -> GatewayConfig:
        with self._lock:
            if self.path.exists():
                payload = json.loads(self.path.read_text(encoding="utf-8"))
                _preserve_legacy_sequence_window(payload)
                migrated = _drop_legacy_compatibility(payload)
                migrated = _drop_retired_buffering(payload) or migrated
                self._config = GatewayConfig.model_validate(payload)
                if migrated:
                    self._save_locked(self._config)
            return self.snapshot()

    def snapshot(self) -> GatewayConfig:
        with self._lock:
            return GatewayConfig.model_validate(self._config.model_dump())

    def public_document(self) -> dict[str, Any]:
        with self._lock:
            return {
                "schema_version": self._config.schema_version,
                "forwarding_enabled": self._config.forwarding_enabled,
                "active_profile_id": self._config.active_profile_id,
                "profiles": [public_profile(profile) for profile in self._config.profiles],
            }

    def listener_settings(self) -> ListenerSettings | None:
        with self._lock:
            return self._config.listener_settings

    def forwarding_enabled(self) -> bool:
        with self._lock:
            return self._config.forwarding_enabled

    def set_forwarding_enabled(self, enabled: bool) -> None:
        with self._lock:
            candidate = GatewayConfig.model_validate(
                {
                    **self._config.model_dump(),
                    "forwarding_enabled": enabled,
                }
            )
            self._save_locked(candidate)

    def active_profile(self) -> ControllerProfile | None:
        with self._lock:
            profile = self._config.active_profile()
            return ControllerProfile.model_validate(profile.model_dump()) if profile else None

    def upsert_profile(
        self,
        payload: dict[str, Any],
        profile_id: str | None = None,
        *,
        listener_settings: ListenerSettings | None = None,
    ) -> ControllerProfile:
        with self._lock:
            existing = next(
                (profile for profile in self._config.profiles if profile.id == profile_id),
                None,
            )
            candidate = dict(payload)
            if existing is not None:
                timing = candidate.get("timing", {})
                if isinstance(timing, dict):
                    candidate["timing"] = {**existing.timing.model_dump(), **timing}
            candidate.pop("compatibility", None)
            candidate.pop("access_key_configured", None)
            clear_secret = bool(candidate.pop("clear_access_key", False))
            submitted_secret = candidate.pop("access_key", None)
            if profile_id is not None:
                candidate["id"] = profile_id
            if clear_secret:
                candidate["access_key"] = None
            elif submitted_secret:
                candidate["access_key"] = SecretStr(str(submitted_secret))
            elif existing is not None:
                candidate["access_key"] = existing.access_key
            profile = ControllerProfile.model_validate(candidate)
            profiles = [item for item in self._config.profiles if item.id != profile.id]
            profiles.append(profile)
            active_id = self._config.active_profile_id
            if active_id is None:
                active_id = profile.id
            config = self._config.model_copy(update={
                "listener_settings": listener_settings or self._config.listener_settings,
                "active_profile_id": active_id,
                "profiles": profiles,
            })
            self._save_locked(config)
            return ControllerProfile.model_validate(profile.model_dump())

    def delete_profile(self, profile_id: str) -> None:
        with self._lock:
            profiles = [profile for profile in self._config.profiles if profile.id != profile_id]
            if len(profiles) == len(self._config.profiles):
                raise KeyError("profile not found")
            active_id = self._config.active_profile_id
            if active_id == profile_id:
                active_id = profiles[0].id if profiles else None
            config = self._config.model_copy(
                update={"active_profile_id": active_id, "profiles": profiles},
            )
            self._save_locked(config)

    def activate_profile(self, profile_id: str) -> None:
        with self._lock:
            if not any(profile.id == profile_id for profile in self._config.profiles):
                raise KeyError("profile not found")
            self._save_locked(self._config.model_copy(update={"active_profile_id": profile_id}))

    def _save_locked(self, config: GatewayConfig) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = config.model_dump(mode="json", exclude={"profiles"}, exclude_none=True)
        payload["active_profile_id"] = config.active_profile_id
        payload["profiles"] = [_profile_storage(profile) for profile in config.profiles]
        descriptor, temporary = tempfile.mkstemp(
            prefix=f".{self.path.name}.",
            dir=self.path.parent,
            text=True,
        )
        try:
            os.fchmod(descriptor, 0o600)
            with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                json.dump(payload, stream, ensure_ascii=False, indent=2)
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.path)
            self._config = config
        except Exception:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass
            raise
