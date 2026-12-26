"""The measurement sets stay frozen (D52): any edit must be recorded in eval/data/FROZEN.yaml (version, change
note, new checksum) in the same commit."""
import hashlib

import pytest
import yaml

from app.config import ROOT

REGISTRY = yaml.safe_load((ROOT / "eval" / "data" / "FROZEN.yaml").read_text(encoding="utf-8"))["files"]


def _sha(path) -> str:
    return hashlib.sha256((ROOT / path).read_bytes().replace(b"\r\n", b"\n")).hexdigest()


@pytest.mark.parametrize("path", sorted(REGISTRY))
def test_frozen_file_matches_its_recorded_checksum(path):
    entry = REGISTRY[path]
    assert _sha(path) == entry["sha256"], (
        f"{path} changed. If that is deliberate, bump its version in eval/data/FROZEN.yaml, add a line under "
        f"`changes` saying what changed and why, and set sha256 to {_sha(path)}.")


@pytest.mark.parametrize("path", sorted(REGISTRY))
def test_every_version_has_a_change_note(path):
    entry = REGISTRY[path]
    assert entry["changes"] and any(str(c).startswith(str(entry["version"])) for c in entry["changes"]), path


def test_the_tuning_set_is_not_frozen():
    assert "tests/guardrails/journey_dev.yaml" not in REGISTRY
