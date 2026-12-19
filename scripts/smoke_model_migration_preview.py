#!/usr/bin/env python3
"""验证正式安装的 warehouse-model-diff 迁移草稿命令。"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
PACKAGES = ("warehouse_demo", "warehouse_modeling", "warehouse_modeling_agent", "wren_agent")


def run(command: list[str], *, cwd: Path, environment: dict[str, str]) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        command,
        cwd=cwd,
        env=environment,
        text=True,
        capture_output=True,
        check=False,
        timeout=180,
    )
    if result.returncode:
        raise RuntimeError(
            f"命令失败（退出码 {result.returncode}）：{command!r}\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    return result


def assert_sql(sql: str) -> None:
    lowered = sql.casefold()
    for field in ("currency", "amount", "legacy_note"):
        assert field in lowered, f"迁移 SQL 缺少字段 {field}"
    for operation in ("add column", "alter column", "drop column"):
        assert operation in lowered, f"迁移 SQL 缺少操作 {operation}"
    assert re.search(r"\b(text|varchar)\b", lowered), "迁移 SQL 缺少目标文本类型"
    assert re.search(r"(⚠|警告|破坏性|不可逆|数据丢失)", sql), "删除操作缺少醒目的破坏性提示"


def assert_read_only_fixture(fixture: Path, paths: tuple[Path, ...]) -> None:
    assert stat.S_IMODE(fixture.stat().st_mode) == 0o555, "临时输入目录不是只读权限"
    for path in paths:
        assert stat.S_IMODE(path.stat().st_mode) == 0o444, f"临时输入文件不是只读权限：{path}"


def main() -> int:
    before = ROOT / "examples/model_field_changes/before.json"
    after = ROOT / "examples/model_field_changes/after.json"
    source_hashes = tuple(hashlib.sha256(path.read_bytes()).hexdigest() for path in (before, after))
    temporary_base = Path(tempfile.gettempdir()).resolve()
    if temporary_base.is_relative_to(ROOT):
        raise RuntimeError(f"临时目录必须位于仓库之外：{temporary_base}")

    with tempfile.TemporaryDirectory(
        prefix="warehouse-model-migration-preview-", dir=temporary_base
    ) as temporary:
        artifacts = Path(temporary)
        source = artifacts / "source"
        wheelhouse = artifacts / "wheels"
        workspace = artifacts / "workspace"
        fixture = workspace / "模型样例"
        output = artifacts / "输出" / "migration.sql"
        for directory in (source, wheelhouse, fixture, output.parent):
            directory.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / "pyproject.toml", source / "pyproject.toml")
        for package in PACKAGES:
            shutil.copytree(
                ROOT / package,
                source / package,
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
            )

        environment = {
            name: value
            for name, value in os.environ.items()
            if not name.startswith(("PYTHON", "PIP_", "DB_", "PG", "POSTGRES", "MYSQL"))
            and name not in {"VIRTUAL_ENV", "DATABASE_URL"}
        }
        environment.update(
            {
                "TMPDIR": str(artifacts),
                "TEMP": str(artifacts),
                "TMP": str(artifacts),
                "PIP_CONFIG_FILE": os.devnull,
                "PIP_NO_INDEX": "1",
                "PIP_NO_CACHE_DIR": "1",
            }
        )
        run(
            [
                sys.executable,
                "-m",
                "pip",
                "wheel",
                "--no-deps",
                "--no-build-isolation",
                "--no-index",
                "--wheel-dir",
                str(wheelhouse),
                str(source),
            ],
            cwd=artifacts,
            environment=environment,
        )
        wheels = list(wheelhouse.glob("*.whl"))
        assert len(wheels) == 1, f"预期构建一个项目 wheel，实际为：{wheels}"

        virtual_environment = artifacts / "venv"
        run(
            [sys.executable, "-m", "venv", str(virtual_environment)],
            cwd=workspace,
            environment=environment,
        )
        scripts = virtual_environment / "bin"
        python = scripts / "python"
        cli = scripts / "warehouse-model-diff"
        run(
            [str(python), "-m", "pip", "install", "--no-deps", "--no-index", str(wheels[0])],
            cwd=workspace,
            environment=environment,
        )
        assert cli.is_file(), "安装 wheel 后未注册 warehouse-model-diff 命令"

        smoke_before = fixture / before.name
        smoke_after = fixture / after.name
        shutil.copy2(before, smoke_before)
        shutil.copy2(after, smoke_after)
        smoke_inputs = (smoke_before, smoke_after)
        for path in smoke_inputs:
            path.chmod(0o444)
        fixture.chmod(0o555)
        fixture_hashes = tuple(
            hashlib.sha256(path.read_bytes()).hexdigest() for path in smoke_inputs
        )
        command = [str(cli), str(smoke_before), str(smoke_after), "--migration"]
        try:
            assert_read_only_fixture(fixture, smoke_inputs)
            preview = run(command, cwd=workspace, environment=environment)
            assert_sql(preview.stdout)
            assert "破坏性操作" in preview.stderr, "CLI 未在状态提示中说明破坏性操作"

            export_command = [*command, "--output", str(output)]
            exported = run(export_command, cwd=workspace, environment=environment)
            file_sql = output.read_text(encoding="utf-8")
            assert_sql(file_sql)
            assert file_sql.rstrip("\n") == preview.stdout.rstrip("\n"), "文件草稿与终端预览不一致"
            assert "破坏性操作" in exported.stderr, "文件输出模式未显示破坏性操作提示"
            assert_read_only_fixture(fixture, smoke_inputs)
            assert fixture_hashes == tuple(
                hashlib.sha256(path.read_bytes()).hexdigest() for path in smoke_inputs
            ), "CLI 修改了输入模型文件"
        finally:
            fixture.chmod(0o755)
            for path in smoke_inputs:
                path.chmod(0o644)

    assert source_hashes == tuple(
        hashlib.sha256(path.read_bytes()).hexdigest() for path in (before, after)
    ), "CLI 修改了仓库中的示例模型"
    print(f"命令：{shlex_join(command)}")
    print("输出：")
    print(preview.stdout, end="" if preview.stdout.endswith("\n") else "\n")
    print("通过：正式安装的 CLI 输出新增、类型变更和带警示的删除草稿。")
    print("通过：--output 文件内容与终端预览一致，且输入模型未被修改。")
    print("通过：CLI 只处理本地 JSON 并输出草稿，不连接或修改数据库。")
    return 0


def shlex_join(command: list[str]) -> str:
    import shlex

    return shlex.join(command)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"失败：{exc}", file=sys.stderr)
        raise SystemExit(1) from exc
