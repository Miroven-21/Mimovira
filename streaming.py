"""Local per-model profiles and portable backups (no authentication tokens)."""

import json

from dataclasses import asdict, replace
from pathlib import Path

from safe_files import bounded_bytes, export_json, parse_json, read_json
from persistence import contents, digest, preserve, transaction, replace_pair
from identity import BACKUP_FORMAT
from settings import Settings, upgrade_eye_settings

EXCLUDED = {"udp_port", "vts_port", "fps", "demo"}
PROFILE_FIELDS = set(Settings.__dataclass_fields__) - EXCLUDED


def profile_values(settings):
    return {k: v for k, v in asdict(settings).items() if k in PROFILE_FIELDS}


def apply_profile(settings, values):
    if not isinstance(values, dict):
        raise ValueError("Invalid profile settings")
    candidate = replace(
        settings, **{k: v for k, v in upgrade_eye_settings(values).items() if k in PROFILE_FIELDS}
    )
    validate_settings(candidate)
    return candidate


def validate_settings(settings):
    settings.validate()


def decode_settings(data):
    if not isinstance(data, dict):
        raise ValueError("Invalid settings")
    candidate = Settings.from_saved(data)
    validate_settings(candidate)
    return candidate


class StreamingStore:
    def __init__(self, storage):
        self.storage = storage
        self.profiles = {}
        self.auto_load = False
        self.auto_connect = False
        self.load()

    @staticmethod
    def validate(data):
        if (
            not isinstance(data, dict)
            or type(data.get("schema")) is not int
            or data.get("schema") != 1
        ):
            raise ValueError("Unsupported profile format")
        profiles = data.get("profiles")
        if not isinstance(profiles, dict) or len(profiles) > 512:
            raise ValueError("Invalid profiles")
        clean = {}
        for key, entry in profiles.items():
            if (
                not isinstance(key, str)
                or not key
                or len(key) > 256
                or not key.isprintable()
                or not isinstance(entry, dict)
                or not isinstance(entry.get("name"), str)
                or len(entry["name"]) > 256
                or not entry["name"].isprintable()
            ):
                raise ValueError("Invalid model profile")
            clean[key] = {
                "name": entry["name"],
                "settings": profile_values(
                    apply_profile(Settings.desktop(), entry.get("settings"))
                ),
            }
        for key in ("auto_load", "auto_connect"):
            if type(data.get(key, False)) is not bool:
                raise ValueError("Invalid streaming preference")
        return clean, data.get("auto_load", False), data.get("auto_connect", False)

    @property
    def path(self):
        return self.storage.directory / "streaming.json"

    def load(self):
        self.recovery = None
        with transaction(self.storage.directory):
            raw = contents(self.path)
            self.revision = digest(raw)
            if raw is None:
                return
            data = None
            try:
                data = parse_json(raw)
                self.profiles, self.auto_load, self.auto_connect = self.validate(data)
            except (ValueError, TypeError):
                # A successful backup is mandatory before a repaired store can be adopted.
                self.recovery = preserve(self.storage.directory, "streaming-invalid-", raw)
                if (
                    isinstance(data, dict)
                    and data.get("schema") == 1
                    and isinstance(data.get("profiles"), dict)
                ):
                    for key, entry in data["profiles"].items():
                        if len(self.profiles) == 512:
                            break
                        try:
                            valid, _, _ = self.validate({"schema": 1, "profiles": {key: entry}})
                        except (ValueError, TypeError):
                            continue
                        self.profiles.update(valid)
                self.auto_load = self.auto_connect = False

    def data(self):
        return {
            "schema": 1,
            "profiles": self.profiles,
            "auto_load": self.auto_load,
            "auto_connect": self.auto_connect,
        }

    def _commit(self, data, *, settings=None, repair=False):
        if self.recovery and not repair:
            raise ValueError("Review the recovered profiles before saving.")
        clean, auto, connect = self.validate(data)
        normalized = dict(data, profiles=clean)
        if len(json.dumps(normalized, ensure_ascii=False, indent=2).encode()) > 5_000_000:
            raise ValueError("Profiles exceed the storage size limit.")
        with transaction(self.storage.directory):
            if digest(contents(self.path)) != self.revision:
                raise ValueError("Profiles changed elsewhere. Restart before saving.")
            if settings is None:
                self.storage._write("streaming.json", normalized)
            else:
                settings.validate()
                self.storage.check_settings()
                # Compare JSON arrays with JSON arrays, including calibration tuples.
                replace_pair(
                    self.storage,
                    json.loads(json.dumps(asdict(settings))),
                    json.loads(json.dumps(normalized)),
                )
                self.storage.invalid_settings = False
                self.storage.settings_revision = self.storage._revision()
            self.revision = digest(contents(self.path))
        self.profiles, self.auto_load, self.auto_connect = clean, auto, connect
        self.recovery = None

    def repair(self):
        if (
            not self.recovery
            or self.recovery.is_symlink()
            or not self.recovery.is_file()
            or digest(contents(self.path)) != digest(bounded_bytes(self.recovery, 5_000_000))
        ):
            raise ValueError("Recovery copy missing or changed.")
        self._commit(self.data(), repair=True)

    def restore(self, settings, profiles, auto_load, auto_connect):
        self._commit(
            dict(schema=1, profiles=profiles, auto_load=auto_load, auto_connect=auto_connect),
            settings=settings,
        )

    def preferences(self, auto_load, auto_connect):
        self._commit(dict(self.data(), auto_load=auto_load, auto_connect=auto_connect))

    def save(self):
        self._commit(self.data())

    def delete(self, model_id):
        profiles = dict(self.profiles)
        if model_id not in profiles:
            raise ValueError("No profile for the current model.")
        del profiles[model_id]
        self._commit(dict(self.data(), profiles=profiles))

    def put(self, model_id, name, settings):
        if not model_id:
            raise ValueError("Load a model first")
        profiles = dict(self.profiles)
        profiles[model_id] = {"name": name or model_id, "settings": profile_values(settings)}
        self._commit(dict(self.data(), profiles=profiles))

    def export(self, path, settings):
        settings.validate()
        data = {
            "format": BACKUP_FORMAT,
            "schema": 1,
            "settings": asdict(replace(settings, demo=False)),
            "streaming": self.data(),
        }
        if len(json.dumps(data, ensure_ascii=False, indent=2).encode()) > 5_000_000:
            raise ValueError("Backup too large. No file written.")
        export_json(path, data, self.storage.directory)

    def read_backup(self, path):
        path = Path(path)
        if path.stat().st_size > 5_000_000:
            raise ValueError("Backup file is too large")
        data = read_json(path)
        if (
            not isinstance(data, dict)
            or data.get("format") not in (BACKUP_FORMAT, "LiveLinkFace-VTS backup")
            or type(data.get("schema")) is not int
            or data.get("schema") != 1
        ):
            raise ValueError("Unsupported backup file")
        settings = decode_settings(data.get("settings"))
        profiles, auto_load, auto_connect = self.validate(data.get("streaming"))
        return settings, profiles, auto_load, auto_connect
