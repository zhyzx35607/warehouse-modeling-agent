#!/usr/bin/env python3
"""Smoke-test the unused-model CLI with the checked-in example blueprints."""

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
CLI_NAME = "warehouse-model-unused-models"
EXAMPLES = ROOT / "examples" / "unused_models"
EXPECTED_UPSTREAM = (
    "dws_customer_monthly",
    "dwd_customer",
    "ods_customer",
)
EXPECTED_CANDIDATE_PATHS = {
    "ads_customer_monthly": EXAMPLES / "04_ads_customer_monthly.json",
    "ads_customer_retention": EXAMPLES / "05_ads_customer_retention.json",
}
COMMAND_TIMEOUT_SECONDS = 120


def run_command(
    command: list[str],
    environment: dict[str, str],
    working_directory: Path,
) -> subprocess.CompletedProcess[str]:
    print("$", " ".join(command), flush=True)
    result = subprocess.run(
        command,
        cwd=working_directory,
        env=environment,
        text=True,
        capture_output=True,
        check=False,
        timeout=COMMAND_TIMEOUT_SECONDS,
    )
    return result


def run_cli(
    cli: Path,
    environment: dict[str, str],
    model_path: Path,
    *arguments: str,
) -> subprocess.CompletedProcess[str]:
    result = run_command(
        [str(cli), str(model_path), *arguments],
        environment,
        ROOT,
    )
    if result.returncode != 0:
        raise AssertionError(
            f"CLI 失败（退出码 {result.returncode}）：{cli} {model_path}\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    if result.stderr:
        raise AssertionError(f"CLI 成功时写入 stderr：{result.stderr}")
    return result


def clean_environment(pip_cache: Path) -> dict[str, str]:
    environment = os.environ.copy()
    environment.pop("PYTHONPATH", None)
    environment.pop("PYTHONHOME", None)
    environment["PIP_CACHE_DIR"] = str(pip_cache)
    environment["PIP_DISABLE_PIP_VERSION_CHECK"] = "1"
    environment["PIP_NO_INPUT"] = "1"
    return environment


def copy_build_sources(destination: Path) -> None:
    shutil.copy2(ROOT / "pyproject.toml", destination / "pyproject.toml")
    shutil.copytree(
        ROOT / "warehouse_demo",
        destination / "warehouse_demo",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )


def read_candidates(output: str) -> list[dict[str, object]]:
    try:
        report = json.loads(output)
    except json.JSONDecodeError as error:
        raise AssertionError(f"CLI 未输出有效 JSON：{output!r}") from error

    if isinstance(report, list):
        candidates = report
    elif isinstance(report, dict):
        candidates = report.get("candidates")
    else:
        candidates = None
    if not isinstance(candidates, list):
        raise AssertionError(f"JSON 报告没有候选模型列表：{report!r}")
    if not all(isinstance(candidate, dict) for candidate in candidates):
        raise AssertionError(f"候选模型必须是对象：{candidates!r}")
    return candidates


def verify_candidates(candidates: list[dict[str, object]]) -> None:
    by_name = {candidate.get("name"): candidate for candidate in candidates}
    expected_names = set(EXPECTED_CANDIDATE_PATHS)
    if set(by_name) != expected_names:
        raise AssertionError(
            f"候选模型不匹配：预期 {sorted(expected_names)}，实际 {sorted(by_name)}"
        )

    for name, expected_path in EXPECTED_CANDIDATE_PATHS.items():
        if not expected_path.is_file():
            raise AssertionError(f"缺少候选模型示例文件：{expected_path}")

        candidate = by_name[name]
        path_value = candidate.get("path")
        if path_value:
            if not isinstance(path_value, str):
                raise AssertionError(f"候选模型 {name} 的文件路径格式错误：{candidate!r}")
            model_path = Path(path_value)
            if not model_path.is_absolute():
                model_path = ROOT / model_path
            if model_path.resolve() != expected_path.resolve():
                raise AssertionError(
                    f"候选模型 {name} 路径错误：预期 {expected_path}，实际 {path_value}"
                )

        upstream = candidate.get("upstream")
        if not isinstance(upstream, list):
            raise AssertionError(f"候选模型 {name} 缺少上游依赖列表：{candidate!r}")
        upstream_names = [
            item.get("name") for item in upstream if isinstance(item, dict)
        ]
        if upstream_names != list(EXPECTED_UPSTREAM):
            raise AssertionError(
                f"候选模型 {name} 上游链不匹配：{upstream!r}"
            )
        distances = [item.get("distance") for item in upstream if isinstance(item, dict)]
        if distances != [1, 2, 3]:
            raise AssertionError(f"候选模型 {name} 上游距离不匹配：{upstream!r}")


def main() -> int:
    if not EXAMPLES.is_dir():
        raise FileNotFoundError(f"缺少未引用模型示例目录：{EXAMPLES}")
    no_candidates = EXAMPLES / "no_candidates"
    if not no_candidates.is_dir():
        raise FileNotFoundError(f"缺少无候选示例目录：{no_candidates}")

    temporary_root = Path(os.environ.get("TMPDIR", tempfile.gettempdir())).resolve()
    with tempfile.TemporaryDirectory(
        prefix="warehouse-unused-models-smoke-",
        dir=temporary_root,
    ) as temporary_directory:
        temporary_path = Path(temporary_directory).resolve()
        if temporary_path.is_relative_to(ROOT):
            raise AssertionError(f"临时导出必须位于仓库之外：{temporary_path}")

        build_source = temporary_path / "wheel-source"
        build_source.mkdir()
        copy_build_sources(build_source)
        wheelhouse = temporary_path / "wheelhouse"
        wheelhouse.mkdir()
        environment = clean_environment(temporary_path / "build-pip-cache")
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
                str(build_source),
            ],
            environment,
            temporary_path,
        )
        if build.returncode:
            raise RuntimeError(
                f"项目 wheel 构建失败，退出码 {build.returncode}\n"
                f"stdout:\n{build.stdout}\nstderr:\n{build.stderr}"
            )
        wheels = list(wheelhouse.glob("*.whl"))
        if len(wheels) != 1:
            raise AssertionError(f"预期构建一个项目 wheel，实际为：{wheels}")

        virtual_environment = temporary_path / "venv"
        venv.EnvBuilder(with_pip=True, system_site_packages=True).create(virtual_environment)
        python = virtual_environment / "bin" / "python"
        cli = virtual_environment / "bin" / CLI_NAME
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
            clean_environment(temporary_path / "install-pip-cache"),
            temporary_path,
        )
        if install.returncode:
            raise RuntimeError(
                f"正式命令安装失败，退出码 {install.returncode}\n"
                f"stdout:\n{install.stdout}\nstderr:\n{install.stderr}"
            )
        if not cli.is_file():
            raise AssertionError(f"wheel 未注册正式命令：{cli}")

        json_result = run_cli(cli, environment, EXAMPLES, "--json")
        candidates = read_candidates(json_result.stdout)
        verify_candidates(candidates)

        manifest_path = temporary_path / "unused-models.md"
        run_cli(cli, environment, EXAMPLES, "--output", str(manifest_path))
        if not manifest_path.is_file():
            raise AssertionError(f"CLI 未生成中文清单：{manifest_path}")
        manifest = manifest_path.read_text(encoding="utf-8")
        required_manifest_terms = (
            "未引用模型",
            *EXPECTED_CANDIDATE_PATHS,
            *EXPECTED_UPSTREAM,
        )
        missing_terms = [term for term in required_manifest_terms if term not in manifest]
        if missing_terms:
            raise AssertionError(f"中文清单缺少内容 {missing_terms}：\n{manifest}")

        empty_result = run_cli(cli, environment, no_candidates)
        if "未发现未引用模型。" not in empty_result.stdout:
            raise AssertionError(
                f"无候选结果提示不正确：预期包含“未发现未引用模型。”，"
                f"实际为 {empty_result.stdout!r}"
            )

    print(
        "通过：2 个候选及其示例文件、三层上游依赖正确；"
        "中文清单导出正常；无候选提示正确。"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
