from scripts import smoke_model_migration_preview


def test_find_cli_uses_current_python_scripts_directory_when_path_is_missing(
    tmp_path, monkeypatch
):
    scripts_directory = tmp_path / "bin"
    scripts_directory.mkdir()
    cli = scripts_directory / "warehouse-model-diff"
    cli.write_text("#!/usr/bin/env python3\n", encoding="utf-8")

    monkeypatch.setattr(
        smoke_model_migration_preview.sysconfig,
        "get_path",
        lambda key: str(scripts_directory) if key == "scripts" else None,
    )
    monkeypatch.setattr(smoke_model_migration_preview.shutil, "which", lambda _: None)

    assert smoke_model_migration_preview.find_cli() == cli.resolve()


def test_find_cli_falls_back_to_path_when_scripts_directory_has_no_cli(
    tmp_path, monkeypatch
):
    path_cli = tmp_path / "warehouse-model-diff"
    path_cli.write_text("#!/usr/bin/env python3\n", encoding="utf-8")

    monkeypatch.setattr(
        smoke_model_migration_preview.sysconfig,
        "get_path",
        lambda key: str(tmp_path / "empty-bin") if key == "scripts" else None,
    )
    monkeypatch.setattr(
        smoke_model_migration_preview.shutil, "which", lambda _: str(path_cli)
    )

    assert smoke_model_migration_preview.find_cli() == path_cli.resolve()
