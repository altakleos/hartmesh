"""Whole-plan arithmetic and typed inventory compatibility, without mount claims."""

import json
from types import SimpleNamespace
from uuid import uuid4

import pytest

from deerflow.config.storage_spaces_config import StoragePlan
from deerflow.spaces.backings import FixedVolumeSpec, PreparedVolumeCatalog, canonical_kind, slot_serves
from deerflow.spaces.provision import INODE_BYTES, KINDS, MAX_SPACES, plan_capacities, plan_counts, storage_fit


def plan(**overrides):
    return StoragePlan(**{**dict(users=10, user_gib=1, synths=20, synth_gib=1, company_gib=1), **overrides})


def slots(tmp_path, kinds):
    return PreparedVolumeCatalog(
        [FixedVolumeSpec(uuid4().hex, tmp_path / f"{i}.volume", tmp_path / f"{i}.img", str(uuid4()), 1 << 30, (1 << 30) // INODE_BYTES, kind=kind) for i, kind in enumerate(kinds)],
        data_disk=tmp_path,
        reserve_bytes=1 << 30,
        reserve_inodes=1024,
    )


@pytest.mark.parametrize("disk_gib,headroom_gib", [(30, 4), (50, 5), (100, 10)])
def test_fit_preserves_larger_of_four_gib_and_ten_percent(tmp_path, monkeypatch, disk_gib, headroom_gib):
    def capacity(free):
        return SimpleNamespace(f_blocks=disk_gib << 30, f_frsize=1, f_bavail=free, f_favail=1024 + 31 * 4)

    monkeypatch.setattr("deerflow.spaces.provision.os.statvfs", lambda p: capacity((31 + headroom_gib) << 30))
    fit = storage_fit(tmp_path, plan(), None)
    assert fit.required == {"user": 10, "synth": 20, "company": 1}
    assert fit.missing_bytes == 31 << 30 and fit.headroom_bytes == headroom_gib << 30
    assert fit.fits
    monkeypatch.setattr("deerflow.spaces.provision.os.statvfs", lambda p: capacity(((31 + headroom_gib) << 30) - 1))
    assert not storage_fit(tmp_path, plan(), None).fits


def test_fit_preserves_four_host_inodes_per_missing_space(tmp_path, monkeypatch):
    monkeypatch.setattr("deerflow.spaces.provision.os.statvfs", lambda p: SimpleNamespace(f_blocks=50 << 30, f_frsize=1, f_bavail=48 << 30, f_favail=1024 + 31 * 4 - 1))
    assert not storage_fit(tmp_path, plan(), None).fits


def test_existing_slots_and_surplus_remove_only_their_kind_from_missing(tmp_path, monkeypatch):
    inventory = slots(tmp_path, ["synth"] * 15)
    monkeypatch.setattr("deerflow.spaces.provision.os.statvfs", lambda p: SimpleNamespace(f_blocks=50 << 30, f_frsize=1, f_bavail=26 << 30, f_favail=2000))
    fit = storage_fit(tmp_path, plan(synths=10), inventory)
    assert fit.present["synth"] == 15 and fit.missing["synth"] == 0
    assert fit.missing_bytes == 11 << 30 and fit.fits


def test_slots_still_labelled_assistant_or_employee_count_as_synth_slots_in_the_plan(tmp_path, monkeypatch):
    """The plan reads the same before and after storage preparation relabels the old kinds."""
    monkeypatch.setattr("deerflow.spaces.provision.os.statvfs", lambda p: SimpleNamespace(f_blocks=50 << 30, f_frsize=1, f_bavail=26 << 30, f_favail=2000))
    fit = storage_fit(tmp_path, plan(synths=14), slots(tmp_path, ["assistant"] * 10 + ["employee"] * 3 + ["synth"]))
    assert fit.present == {"company": 0, "user": 0, "synth": 14}
    assert fit.missing["synth"] == 0 and fit.missing_bytes == 11 << 30


def test_the_plan_counts_one_slot_kind_for_agents_and_the_keys_never_exceed_the_pool_bound(tmp_path, monkeypatch):
    assert KINDS == ("company", "user", "synth")
    assert plan_counts(plan(users=100, synths=100)) == {"user": 100, "synth": 100, "company": 1}
    assert plan_capacities(plan(synth_gib=3)) == {"user": 1 << 30, "synth": 3 << 30, "company": 1 << 30}
    monkeypatch.setattr("deerflow.spaces.provision.os.statvfs", lambda p: SimpleNamespace(f_blocks=1 << 50, f_frsize=1, f_bavail=1 << 49, f_favail=1 << 30))
    assert sum(storage_fit(tmp_path, plan(users=100, synths=100), None).required.values()) == 201 <= MAX_SPACES


def test_a_slot_serves_a_kind_by_its_synth_name_whatever_the_inventory_records():
    assert [canonical_kind(kind) for kind in ("user", "synth", "company", "assistant", "employee", None)] == ["user", "synth", "company", "synth", "synth", None]
    assert slot_serves("employee", "synth") and slot_serves("assistant", "synth") and slot_serves("synth", "synth")
    assert slot_serves("assistant", "employee")
    assert slot_serves(None, "synth") and slot_serves(None, None)
    assert not slot_serves("user", "synth") and not slot_serves("company", "synth") and not slot_serves("synth", "user") and not slot_serves("synth", None)


def test_fit_propagates_unreadable_pool(tmp_path, monkeypatch):
    def denied(path):
        raise OSError("unreadable disk")

    monkeypatch.setattr("deerflow.spaces.provision.os.statvfs", denied)
    with pytest.raises(OSError, match="unreadable disk"):
        storage_fit(tmp_path, plan(), None)


def test_max_spaces_and_inode_ratio():
    assert MAX_SPACES == 256 and INODE_BYTES == 8192


@pytest.mark.parametrize("version", [1, 2])
def test_catalogue_loads_legacy_untyped_and_new_typed_entries(tmp_path, version):
    slot = uuid4().hex
    entry = dict(slot_id=slot, mount_path=str(tmp_path / f"{slot}.volume"), image_path=str(tmp_path / f"{slot}.img"), filesystem_uuid=str(uuid4()), max_bytes=1 << 30, max_inodes=131072)
    if version == 2:
        entry["kind"] = "user"
    path = tmp_path / "inventory.json"
    path.write_text(json.dumps(dict(schema_version=version, data_disk=str(tmp_path), reserve_bytes=1 << 30, reserve_inodes=1024, volumes=[entry])), encoding="utf-8")
    path.chmod(0o440)
    assert PreparedVolumeCatalog.from_manifest(path).volumes[slot].kind == ("user" if version == 2 else None)


@pytest.mark.parametrize("kind", ["user", "synth", "company", "assistant", "employee"])
def test_v2_catalogue_loads_synth_and_the_older_agent_kinds_and_keeps_the_recorded_kind(tmp_path, kind):
    """An inventory not yet relabelled loads; `ai verify` shows its recorded kind."""
    slot = uuid4().hex
    entry = dict(slot_id=slot, mount_path=str(tmp_path / f"{slot}.volume"), image_path=str(tmp_path / f"{slot}.img"), filesystem_uuid=str(uuid4()), max_bytes=1 << 30, max_inodes=131072, kind=kind)
    path = tmp_path / "inventory.json"
    path.write_text(json.dumps(dict(schema_version=2, data_disk=str(tmp_path), reserve_bytes=1 << 30, reserve_inodes=1024, volumes=[entry])), encoding="utf-8")
    path.chmod(0o440)
    assert PreparedVolumeCatalog.from_manifest(path).volumes[slot].kind == kind


@pytest.mark.parametrize("kind", [None, "unknown", 1, True])
def test_v2_catalogue_requires_known_kind(tmp_path, kind):
    slot = uuid4().hex
    entry = dict(slot_id=slot, mount_path=str(tmp_path / f"{slot}.volume"), image_path=str(tmp_path / f"{slot}.img"), filesystem_uuid=str(uuid4()), max_bytes=1 << 30, max_inodes=131072, kind=kind)
    path = tmp_path / "inventory.json"
    path.write_text(json.dumps(dict(schema_version=2, data_disk=str(tmp_path), reserve_bytes=1 << 30, reserve_inodes=1024, volumes=[entry])), encoding="utf-8")
    path.chmod(0o440)
    with pytest.raises(ValueError):
        PreparedVolumeCatalog.from_manifest(path)
