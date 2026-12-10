from pathlib import Path

from modules import local_settings


def test_environment_beats_file_beats_default(tmp_path, monkeypatch):
    settings_file = tmp_path / "local_settings.yml"
    settings_file.write_text("pret_trees:\n  emerald: ~/from-file\nsupervised_run_root: /from/file\n")
    monkeypatch.setattr(local_settings, "LOCAL_SETTINGS_FILE", settings_file)
    monkeypatch.delenv("POKEEMERALD_SOURCE", raising=False)
    monkeypatch.delenv("NUZBOT_SUPERVISED_ROOT", raising=False)
    local_settings.clear_cache()
    try:
        assert local_settings.pret_source_tree("emerald") == Path("~/from-file").expanduser()
        assert local_settings.supervised_run_root() == Path("/from/file")
        monkeypatch.setenv("POKEEMERALD_SOURCE", "/from/env")
        assert local_settings.pret_source_tree("emerald") == Path("/from/env")
    finally:
        local_settings.clear_cache()


def test_defaults_are_scratch_paths_without_a_file(tmp_path, monkeypatch):
    monkeypatch.setattr(local_settings, "LOCAL_SETTINGS_FILE", tmp_path / "missing.yml")
    for variable in ("POKEFIRERED_SOURCE", "NUZBOT_SUPERVISED_ROOT"):
        monkeypatch.delenv(variable, raising=False)
    local_settings.clear_cache()
    try:
        assert local_settings.pret_source_tree("firered").name == "pokefirered_scan"
        assert local_settings.supervised_run_root().name == "nuzbot-supervised"
    finally:
        local_settings.clear_cache()


def test_tracked_files_hold_no_user_specific_absolute_paths():
    import subprocess

    root = local_settings.REPO_ROOT
    listing = subprocess.run(
        ["git", "grep", "-lI", "/Users/", "--", "*.py", "*.yml", "*.yaml", "*.toml", "*.cfg", "*.ini", "*.txt"],
        cwd=root,
        capture_output=True,
        text=True,
    )
    offenders = [line for line in listing.stdout.splitlines() if line != "tests/test_local_settings.py"]
    assert offenders == []
