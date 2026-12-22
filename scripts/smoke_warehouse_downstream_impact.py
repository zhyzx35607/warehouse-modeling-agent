#!/usr/bin/env python3
"""通过正式下游影响 CLI 验证直接、多层下游和未知模型提示。"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import venv


ROOT = Path(__file__).resolve().parents[1]
BLUEPRINT = ROOT / "examples" / "downstream_impact" / "blueprint.json"
CLI_NAME = "warehouse-model-downstream-impact"
TIMEOUT_SECONDS = 120


def run_command(
    command: list[str],
    environment: dict[str, str],
    working_directory: Path,
) -> subprocess.CompletedProcess[str]:
    print("$", " ".join(command), flush=True)
    return subprocess.run(
        command,
        cwd=working_directory,
        env=environment,
        text=True,
        capture_output=True,
        check=False,
        timeout=TIMEOUT_SECONDS,
    )


def clean_environment(pip_cache: Path) -> dict[str, str]:
    environment = os.environ.copy()
    environment.pop("PYTHONPATH", None)
    environment.pop("PYTHONHOME", None)
    environment["PIP_CACHE_DIR"] = str(pip_cache)
    environment["PIP_DISABLE_PIP_VERSION_CHECK"] = "1"
    environment["PIP_NO_INPUT"] = "1"
    return environment


def main() -> int:
    if not BLUEPRINT.is_file():
        raise FileNotFoundError(f"缺少合成下游影响示例：{BLUEPRINT}")

    temporary_root = Path(tempfile.gettempdir()).resolve()
    with tempfile.TemporaryDirectory(
        prefix="warehouse-downstream-impact-smoke-",
        dir=temporary_root,
    ) as temporary_directory:
        temporary_path = Path(temporary_directory)
        source = temporary_path / "source"
        source.mkdir()
        shutil.copy2(ROOT / "pyproject.toml", source / "pyproject.toml")
        for package in ("warehouse_demo", "warehouse_modeling", "warehouse_modeling_agent", "wren_agent"):
            shutil.copytree(
                ROOT / package,
                source / package,
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
            )
        wheelhouse = temporary_path / "wheelhouse"
        wheelhouse.mkdir()
        build = run_command(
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
            clean_environment(temporary_path / "build-pip-cache"),
            temporary_path,
        )
        if build.returncode:
            raise RuntimeError(
                f"项目 wheel 构建失败，退出码 {build.returncode}\n"
                f"stdout:\n{build.stdout}\nstderr:\n{build.stderr}"
            )
        wheels = list(wheelhouse.glob("*.whl"))
        assert len(wheels) == 1, f"预期构建一个项目 wheel，实际为：{wheels}"

        blueprint = temporary_path / "blueprint.json"
        shutil.copy2(BLUEPRINT, blueprint)
        virtual_environment = temporary_path / "venv"
        venv.EnvBuilder(with_pip=True, system_site_packages=True).create(virtual_environment)
        scripts_directory = virtual_environment / "bin"
        python = scripts_directory / "python"
        cli = scripts_directory / CLI_NAME
        environment = clean_environment(temporary_path / "pip-cache")

        install = run_command(
            [
                str(python),
                "-m",
                "pip",
                "install",
                "--no-deps",
                "--no-index",
                str(wheels[0]),
            ],
            environment,
            temporary_path,
        )
        if install.returncode:
            raise RuntimeError(
                f"正式命令安装失败，退出码 {install.returncode}\n"
                f"stdout:\n{install.stdout}\nstderr:\n{install.stderr}"
            )

        success = run_command(
            [str(cli), str(blueprint), "dwd_orders", "--json"],
            environment,
            temporary_path,
        )
        if success.returncode:
            raise RuntimeError(
                f"正式下游影响命令失败，退出码 {success.returncode}\n"
                f"stdout:\n{success.stdout}\nstderr:\n{success.stderr}"
            )
        print(success.stdout, end="")
        try:
            report = json.loads(success.stdout)
        except json.JSONDecodeError as error:
            raise AssertionError(f"正式 CLI 未输出 JSON：{success.stdout!r}") from error

        assert report["table"]["name"] == "dwd_orders", report
        downstream = {item["name"]: item for item in report["downstream"]}
        assert [item["name"] for item in report["downstream"]] == ["dws_orders", "ads_orders"], report
        assert downstream["dws_orders"]["distance"] == 1, downstream
        assert downstream["ads_orders"]["distance"] == 2, downstream
        assert success.stderr == "", success.stderr

        human = run_command([str(cli), str(blueprint), "dwd_orders"], environment, temporary_path)
        assert human.returncode == 0, (human.stdout, human.stderr)
        assert "下游模型（2 项）：" in human.stdout, human.stdout
        assert "dws_orders（层级：DWS，来源：dwd_orders，距离：1）" in human.stdout, human.stdout
        assert "ads_orders（层级：ADS，来源：dws_orders，距离：2）" in human.stdout, human.stdout
        assert human.stderr == "", human.stderr
        print(human.stdout, end="")

        leaf = run_command(
            [str(cli), str(blueprint), "ads_orders", "--json"], environment, temporary_path
        )
        assert leaf.returncode == 0, (leaf.stdout, leaf.stderr)
        assert json.loads(leaf.stdout)["downstream"] == [], leaf.stdout

        ods = run_command(
            [str(cli), str(blueprint), "ods_orders", "--json"], environment, temporary_path
        )
        assert ods.returncode == 0, (ods.stdout, ods.stderr)
        ods_report = json.loads(ods.stdout)
        assert ods_report["table"]["name"] == "ods_orders", ods_report
        assert [item["name"] for item in ods_report["downstream"]] == [
            "dwd_orders",
            "dws_orders",
            "ads_orders",
        ], ods_report
        assert [item["distance"] for item in ods_report["downstream"]] == [1, 2, 3], ods_report
        assert ods.stderr == "", ods.stderr

        standalone = run_command(
            [str(cli), str(blueprint), "standalone_model", "--json"],
            environment,
            temporary_path,
        )
        assert standalone.returncode == 0, (standalone.stdout, standalone.stderr)
        standalone_report = json.loads(standalone.stdout)
        assert standalone_report["table"]["name"] == "standalone_model", standalone_report
        assert standalone_report["downstream"] == [], standalone_report
        assert standalone.stderr == "", standalone.stderr

        unknown = run_command(
            [str(cli), str(blueprint), "missing_model", "--json"],
            environment,
            temporary_path,
        )
        assert unknown.returncode == 2, (
            unknown.returncode,
            unknown.stdout,
            unknown.stderr,
        )
        diagnostic = f"{unknown.stdout}\n{unknown.stderr}"
        assert "missing_model" in diagnostic, diagnostic
        assert any(term in diagnostic for term in ("不存在", "未知", "未找到", "模型")), diagnostic
        assert unknown.stdout == "", unknown.stdout
        assert unknown.stderr == "错误：模型表不存在：missing_model\n", unknown.stderr
        print(unknown.stderr, end="", file=sys.stderr)

    print("通过：正式下游影响 CLI 已核对 dwd_orders 的直接及多层下游、")
    print("ods_orders 的三级下游、独立模型空结果，以及未知模型错误提示。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
