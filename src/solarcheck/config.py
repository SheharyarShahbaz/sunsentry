"""Load and validate a site configuration (YAML)."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml


class ConfigError(ValueError):
    """Raised when a site config is missing a field or has an invalid value."""


@dataclass(frozen=True)
class SiteConfig:
    system_id: int
    name: str
    latitude: float
    longitude: float
    capacity_kw: float
    ac_capacity_kw: float | None
    tilt_deg: float | None
    azimuth_deg: float | None
    timezone: str | None
    data_path: Path
    file_pattern: str
    date_from_filename: str
    years: tuple[int, ...]
    required_columns: dict[str, str]
    optional_columns: dict[str, str]
    source_file: Path | None = None
    units: dict[str, str] = field(default_factory=dict)   # optional: standard name -> declared unit
    feature_set: str = "basic"   # optional model.feature_set: basic | extended | extended_no_lag

    @property
    def column_mapping(self) -> dict[str, str]:
        """All source -> standard name pairs (required first, then optional)."""
        return {**self.required_columns, **self.optional_columns}


def _get(section: Any, key: str, where: str) -> Any:
    if not isinstance(section, dict) or section.get(key) in (None, ""):
        raise ConfigError(f"Missing required field '{where}.{key}'" if where else f"Missing required field '{key}'")
    return section[key]


def _number(value: Any, field: str) -> float:
    try:
        return float(value)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"'{field}' must be a number, got {value!r}") from exc


def _optional_number(value: Any, field: str) -> float | None:
    return None if value is None else _number(value, field)


def _mapping(value: Any, field: str) -> dict[str, str]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ConfigError(f"'{field}' must be a mapping of source column -> standard name")
    return {str(k): str(v) for k, v in value.items()}


def build_config(raw: Any, base_dir: Path | str = ".", source_file: Path | None = None) -> SiteConfig:
    """Validate an already-parsed config dict and return a SiteConfig."""
    if not isinstance(raw, dict):
        raise ConfigError("Config must be a mapping at the top level")

    site = _get(raw, "site", "")
    data = _get(raw, "data", "")
    columns = _get(raw, "columns", "")

    system_id = _get(site, "system_id", "site")
    try:
        system_id = int(system_id)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"'site.system_id' must be an integer, got {system_id!r}") from exc

    data_path = Path(str(_get(data, "path", "data")))
    if not data_path.is_absolute():
        data_path = (Path(base_dir) / data_path).resolve()
    if not data_path.is_dir():
        raise ConfigError(f"'data.path' does not exist or is not a folder: {data_path}")

    years_raw = data.get("years") or []
    if not isinstance(years_raw, list):
        raise ConfigError("'data.years' must be a list of years, e.g. [2013, 2014]")
    try:
        years = tuple(int(y) for y in years_raw)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"'data.years' must contain integers, got {years_raw!r}") from exc

    required = _mapping(_get(columns, "required", "columns"), "columns.required")
    optional = _mapping(columns.get("optional"), "columns.optional")
    if "timestamp" not in required.values():
        raise ConfigError("'columns.required' must map one source column to 'timestamp'")
    targets = list(required.values()) + list(optional.values())
    duplicates = sorted({t for t in targets if targets.count(t) > 1})
    if duplicates:
        raise ConfigError(f"Several source columns map to the same standard name: {duplicates}")
    overlap = sorted(set(required) & set(optional))
    if overlap:
        raise ConfigError(f"Columns listed as both required and optional: {overlap}")
    units = _units(raw.get("units"), set(targets))
    feature_set = _feature_set(raw.get("model"))

    return SiteConfig(
        system_id=system_id,
        name=str(site.get("name") or f"system_{system_id}"),
        latitude=_number(_get(site, "latitude", "site"), "site.latitude"),
        longitude=_number(_get(site, "longitude", "site"), "site.longitude"),
        capacity_kw=_number(_get(site, "capacity_kw", "site"), "site.capacity_kw"),
        ac_capacity_kw=_optional_number(site.get("ac_capacity_kw"), "site.ac_capacity_kw"),
        tilt_deg=_optional_number(site.get("tilt_deg"), "site.tilt_deg"),
        azimuth_deg=_optional_number(site.get("azimuth_deg"), "site.azimuth_deg"),
        timezone=site.get("timezone"),
        data_path=data_path,
        file_pattern=str(_get(data, "file_pattern", "data")),
        date_from_filename=str(data.get("date_from_filename") or "%Y_%m_%d"),
        years=years,
        required_columns=required,
        optional_columns=optional,
        source_file=source_file,
        units=units,
        feature_set=feature_set,
    )


def _feature_set(value: Any) -> str:
    """Optional `model: {feature_set: ...}` section; defaults to the original 'basic' features."""
    from .features import DEFAULT_FEATURE_SET, FEATURE_SETS

    if value is None:
        return DEFAULT_FEATURE_SET
    if not isinstance(value, dict):
        raise ConfigError("'model' must be a mapping, e.g. {feature_set: extended}")
    name = str(value.get("feature_set") or DEFAULT_FEATURE_SET)
    if name not in FEATURE_SETS:
        raise ConfigError(f"'model.feature_set' must be one of {sorted(FEATURE_SETS)}, got {name!r}")
    return name


def _units(value: Any, standard_names: set[str]) -> dict[str, str]:
    """Optional `units:` mapping (standard name -> unit), validated against known conversions."""
    from .checks.units import CONVERSIONS, column_kind  # local import: checks imports config

    units = _mapping(value, "units")
    for std, unit in units.items():
        if std not in standard_names:
            raise ConfigError(f"'units.{std}': not a mapped standard column name")
        kind = column_kind(std)
        if kind is None:
            raise ConfigError(f"'units.{std}': unit conversion is not supported for this column")
        if unit not in CONVERSIONS[kind]:
            raise ConfigError(f"'units.{std}': unknown unit {unit!r}; use one of {sorted(CONVERSIONS[kind])}")
    return units


def load_config(path: Path | str) -> SiteConfig:
    """Read a YAML site config. A relative data.path resolves against the config's folder."""
    path = Path(path)
    if not path.is_file():
        raise ConfigError(f"Config file not found: {path}")
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ConfigError(f"Could not parse YAML in {path}: {exc}") from exc
    return build_config(raw, base_dir=path.parent.resolve(), source_file=path.resolve())
