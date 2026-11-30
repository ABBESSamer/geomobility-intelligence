"""Unit tests for acquisition configuration loading and validation."""

from __future__ import annotations

from pathlib import Path

import pytest

from processing.common.config import load_acquisition_config
from processing.common.exceptions import ConfigurationError


def test_load_default_study_area_config() -> None:
    config = load_acquisition_config()

    assert config.study_area.name == "Paris and Petite Couronne"
    assert config.study_area.code == "IDF_PETITE_COURONNE"
    assert config.study_area.departments == ["75", "92", "93", "94"]
    assert config.study_area.reference_geographic_vintage == "2025-01-01"
    assert config.study_area.analysis_crs == "EPSG:2154"
    assert config.study_area.storage_crs == "EPSG:4326"
    assert config.study_area.allow_bbox_fallback is False
    assert config.http.max_retries == 3


def test_environment_overrides_data_dir_and_log_level(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    custom_data = tmp_path / "custom_data"
    monkeypatch.setenv("GEOMOBILITY_DATA_DIR", str(custom_data))
    monkeypatch.setenv("GEOMOBILITY_LOG_LEVEL", "debug")

    config = load_acquisition_config()

    assert config.data_paths.root == custom_data.resolve()
    assert config.data_paths.raw_source_dir("gtfs") == custom_data.resolve() / "raw" / "gtfs"
    assert config.log_level == "DEBUG"


def test_ensure_directories_creates_expected_tiers(tmp_path: Path) -> None:
    config = load_acquisition_config(data_root=tmp_path / "data")
    config.data_paths.ensure_directories()

    for expected in (
        tmp_path / "data" / "raw" / "gtfs",
        tmp_path / "data" / "raw" / "osm",
        tmp_path / "data" / "raw" / "insee",
        tmp_path / "data" / "raw" / "ign",
        tmp_path / "data" / "interim",
        tmp_path / "data" / "processed",
        tmp_path / "data" / "metadata",
    ):
        assert expected.is_dir()


def test_missing_config_file_raises_configuration_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError, match="not found"):
        load_acquisition_config(config_path=tmp_path / "missing.yaml")


def test_invalid_yaml_raises_configuration_error(tmp_path: Path) -> None:
    bad_yaml = tmp_path / "bad.yaml"
    bad_yaml.write_text("study_area: [unclosed", encoding="utf-8")

    with pytest.raises(ConfigurationError, match="Unable to read YAML"):
        load_acquisition_config(config_path=bad_yaml)


def test_invalid_crs_format_raises_configuration_error(tmp_path: Path) -> None:
    invalid_cfg = tmp_path / "invalid_crs.yaml"
    invalid_cfg.write_text(
        """
study_area:
  name: "Test Area"
  code: "TEST"
  region: "Île-de-France"
  country: "France"
  departments: ["75"]
  reference_geographic_vintage: "2025-01-01"
  analysis_crs: "WGS84"
""",
        encoding="utf-8",
    )

    with pytest.raises(ConfigurationError, match="EPSG"):
        load_acquisition_config(config_path=invalid_cfg)


def test_unknown_source_key_raises_configuration_error(tmp_path: Path) -> None:
    config = load_acquisition_config(data_root=tmp_path / "data")

    with pytest.raises(ConfigurationError, match="Unknown source key"):
        config.data_paths.raw_source_dir("unknown_provider")
