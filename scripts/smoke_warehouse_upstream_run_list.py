#!/usr/bin/env python3
"""通过隔离安装的正式 CLI 验证模型上游运行清单。"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import venv


ROOT = Path(__file__).resolve().parents[1]
CATALOG = ROOT / "examples" / "upstream_run_list" / "catalog"
CLI_NAME = "warehouse-model-upstream-run-list"
PACKAGE_DIRECTORIES = (
    "warehouse_demo",
    "warehouse_modeling",
    "warehouse_modeling_agent",
    "wren_agent",
)
TIMEOUT_SECONDS = 300
EXPECTED_MODELS = {
    "ods_orders",
    "dwd_orders",
    "dws_daily",
    "dws_region",
    "ads_report",
}
EXPECTED_RUN_ORDER = [
    "ods_orders",
    "dwd_orders",
    "dws_daily",
    "dws_region",
    "ads_report",
]
EXPECTED_EDGES = {
    ("ods_orders", "dwd_orders", "source"),
    ("dwd_orders", "dws_daily", "source"),
    ("dwd_orders", "dws_region", "depends_on"),
    ("dws_daily", "ads_report", "source"),
    ("dws_region", "ads_report", "depends_on"),
}


def clean_environment(temporary_path: Path) -> dict[str, str]:
    temporary_directory = temporary_path / "tmp"
    cache_directory = temporary_path / "cache"
    temporary_directory.mkdir()
    cache_directory.mkdir()
    environment = os.environ.copy()
    environment.pop("PYTHONPATH", None)
    environment.pop("PYTHONHOME", None)
    for variable in ("TMPDIR", "TMP", "TEMP"):
        environment[variable] = str(temporary_directory)
    environment["XDG_CACHE_HOME"] = str(cache_directory)
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    environment["PYTHONNOUSERSITE"] = "1"
    environment["PYTHONUTF8"] = "1"
    environment["PIP_CACHE_DIR"] = str(cache_directory / "pip")
    environment["PIP_CONFIG_FILE"] = os.devnull
    environment["PIP_DISABLE_PIP_VERSION_CHECK"] = "1"
    environment["PIP_NO_INPUT"] = "1"
    return environment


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
        encoding="utf-8",
        capture_output=True,
        check=False,
        timeout=TIMEOUT_SECONDS,
    )


def assert_success(result: subprocess.CompletedProcess[str]) -> None:
    assert result.returncode == 0, (
        result.returncode,
        result.stdout,
        result.stderr,
    )
    assert result.stderr == "", result.stderr


def snapshot_inputs(directory: Path) -> dict[str, tuple[str, str]]:
    snapshot = {}
    for path in sorted(directory.rglob("*")):
        mode = path.lstat().st_mode
        if stat.S_ISLNK(mode):
            kind = "symlink"
            content = os.fsencode(os.readlink(path))
        elif stat.S_ISREG(mode):
            kind = "file"
            content = path.read_bytes()
        elif stat.S_ISDIR(mode):
            kind = "directory"
            content = b""
        else:
            raise AssertionError(f"输入目录包含不支持的文件类型：{path}")
        snapshot[path.relative_to(directory).as_posix()] = (
            kind,
            hashlib.sha256(content).hexdigest(),
        )
    return snapshot


def read_report(result: subprocess.CompletedProcess[str]) -> dict:
    assert_success(result)
    try:
        report = json.loads(result.stdout)
    except json.JSONDecodeError as error:
        raise AssertionError(f"正式 CLI 未输出 JSON：{result.stdout!r}") from error
    assert isinstance(report, dict), report
    return report


def named_items(value: object) -> set[str]:
    assert isinstance(value, list), value
    names = set()
    for item in value:
        if isinstance(item, str):
            names.add(item)
        else:
            assert isinstance(item, dict), item
            name = item.get("name")
            if name is None:
                name = item.get("model")
            assert isinstance(name, str), item
            names.add(name)
    return names


def edge_tuples(report: dict) -> set[tuple[str, str, str]]:
    edges = report.get("edges")
    assert isinstance(edges, list), report
    normalized = set()
    for edge in edges:
        assert isinstance(edge, dict), edge
        source = edge.get("source")
        target = edge.get("target")
        via = edge.get("via")
        assert all(isinstance(value, str) for value in (source, target, via)), edge
        normalized.add((source, target, via))
    return normalized


def model_reasons(report: dict) -> dict[str, set[tuple[str, str]]]:
    models = report.get("models")
    assert isinstance(models, list), report
    reasons_by_model = {}
    for model in models:
        assert isinstance(model, dict), model
        name = model.get("name")
        reasons = model.get("reasons")
        assert isinstance(name, str), model
        assert isinstance(reasons, list), model
        normalized = set()
        for reason in reasons:
            assert isinstance(reason, dict), reason
            reason_model = reason.get("model")
            via = reason.get("via")
            assert isinstance(reason_model, str) and isinstance(via, str), reason
            normalized.add((reason_model, via))
        reasons_by_model[name] = normalized
    return reasons_by_model


def verify_main_report(report: dict) -> None:
    assert report.get("target_model") == "ads_report", report
    assert named_items(report.get("models")) == EXPECTED_MODELS, report
    assert report.get("run_order") == EXPECTED_RUN_ORDER, report
    assert report.get("external_sources") == [
        {"model": "ods_orders", "source": "raw_orders"}
    ], report
    edges = edge_tuples(report)
    assert edges == EXPECTED_EDGES, report
    assert all(source in EXPECTED_MODELS and target in EXPECTED_MODELS
               for source, target, _ in edges), report
    order_positions = {
        model: index for index, model in enumerate(report["run_order"])
    }
    assert all(order_positions[source] < order_positions[target]
               for source, target, _ in edges), report
    assert report.get("cycles") == [], report
    assert report.get("unresolved_references") == [], report
    assert model_reasons(report) == {
        "ods_orders": {("dwd_orders", "source")},
        "dwd_orders": {
            ("dws_daily", "source"),
            ("dws_region", "depends_on"),
        },
        "dws_daily": {("ads_report", "source")},
        "dws_region": {("ads_report", "depends_on")},
        "ads_report": {("ads_report", "selected")},
    }, report


def verify_cycle_report(report: dict) -> None:
    expected_models = {"cycle_a", "cycle_b", "cycle_report"}
    assert report.get("target_model") == "cycle_report", report
    assert named_items(report.get("models")) == expected_models, report
    assert report.get("run_order") is None, report
    cycles = report.get("cycles")
    assert isinstance(cycles, list) and len(cycles) == 1, report
    assert cycles[0] in (
        ["cycle_a", "cycle_b", "cycle_a"],
        ["cycle_b", "cycle_a", "cycle_b"],
    ), report
    assert EXPECTED_EDGES.isdisjoint(edge_tuples(report)), report
    assert edge_tuples(report) == {
        ("cycle_a", "cycle_b", "source"),
        ("cycle_b", "cycle_a", "source"),
        ("cycle_b", "cycle_report", "depends_on"),
    }, report
    assert report.get("unresolved_references") == [], report


def copy_build_sources(destination: Path) -> None:
    shutil.copy2(ROOT / "pyproject.toml", destination / "pyproject.toml")
    for directory in PACKAGE_DIRECTORIES:
        shutil.copytree(
            ROOT / directory,
            destination / directory,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )


def main() -> int:
    if not CATALOG.is_dir():
        raise FileNotFoundError(f"缺少上游运行清单示例目录：{CATALOG}")

    temporary_root = Path(os.environ.get("TMPDIR") or tempfile.gettempdir()).resolve()
    with tempfile.TemporaryDirectory(
        prefix="warehouse-upstream-run-list-smoke-",
        dir=temporary_root,
    ) as temporary_directory:
        temporary_path = Path(temporary_directory).resolve()
        assert not temporary_path.is_relative_to(ROOT), temporary_path
        environment = clean_environment(temporary_path)

        source = temporary_path / "source"
        source.mkdir()
        copy_build_sources(source)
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
            environment,
            temporary_path,
        )
        assert_success(build)
        wheels = list(wheelhouse.glob("*.whl"))
        assert len(wheels) == 1, f"预期构建一个项目 wheel，实际为：{wheels}"

        virtual_environment = temporary_path / "venv"
        venv.EnvBuilder(with_pip=True, system_site_packages=False).create(virtual_environment)
        scripts_directory = virtual_environment / ("Scripts" if os.name == "nt" else "bin")
        python = scripts_directory / ("python.exe" if os.name == "nt" else "python")
        cli = scripts_directory / (f"{CLI_NAME}.exe" if os.name == "nt" else CLI_NAME)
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
        assert_success(install)
        assert cli.is_file(), cli

        workspace = temporary_path / "workspace"
        workspace.mkdir()
        catalog = workspace / "catalog"
        shutil.copytree(CATALOG, catalog)
        initial_snapshot = snapshot_inputs(catalog)

        def query(target: str, *arguments: str) -> subprocess.CompletedProcess[str]:
            return run_command(
                [str(cli), str(catalog), target, *arguments],
                environment,
                workspace,
            )

        help_output = run_command([str(cli), "--help"], environment, workspace)
        assert_success(help_output)
        assert "用法：" in help_output.stdout, help_output.stdout
        assert "目标模型" in help_output.stdout, help_output.stdout
        assert "生成" in help_output.stdout, help_output.stdout

        main_report = read_report(query("ads_report", "--json"))
        verify_main_report(main_report)

        cycle_report = read_report(query("cycle_report", "--json"))
        verify_cycle_report(cycle_report)

        cycle_output = query("cycle_report")
        assert_success(cycle_output)
        cycle_text = cycle_output.stdout
        assert "循环依赖警告：" in cycle_text, cycle_text
        assert "无法生成线性运行顺序" in cycle_text, cycle_text
        assert " → ".join(cycle_report["cycles"][0]) in cycle_text, cycle_text
        assert "  1. " not in cycle_text, cycle_text

        cycle_markdown = query("cycle_report", "--markdown")
        assert_success(cycle_markdown)
        assert "闭包内模型（顺序不可用）" in cycle_markdown.stdout, cycle_markdown.stdout
        assert "| 顺序 |" not in cycle_markdown.stdout, cycle_markdown.stdout
        assert "循环依赖警告" in cycle_markdown.stdout, cycle_markdown.stdout
        assert " → ".join(
            f"`{name}`" for name in cycle_report["cycles"][0]
        ) in cycle_markdown.stdout, cycle_markdown.stdout

        markdown = query("ads_report", "--markdown")
        assert_success(markdown)
        assert "ads_report" in markdown.stdout, markdown.stdout
        assert "`ods_orders` 读取外部源 `raw_orders`" in markdown.stdout, markdown.stdout
        assert "运行顺序：" + " → ".join(
            f"`{name}`" for name in EXPECTED_RUN_ORDER
        ) in markdown.stdout, markdown.stdout
        assert all(
            f"| {index} | `{name}` |" in markdown.stdout
            for index, name in enumerate(EXPECTED_RUN_ORDER, 1)
        ), markdown.stdout
        assert all(
            f"- `{name}`：`{reason}`" in markdown.stdout
            for name, reason in (
                ("ods_orders", "由 dwd_orders 的 source 依赖纳入"),
                ("dwd_orders", "由 dws_daily 的 source 依赖纳入"),
                ("dwd_orders", "由 dws_region 的 depends_on 依赖纳入"),
                ("dws_daily", "由 ads_report 的 source 依赖纳入"),
                ("dws_region", "由 ads_report 的 depends_on 依赖纳入"),
                ("ads_report", "用户选择的目标模型"),
            )
        ), markdown.stdout
        assert "ads_marketing" not in markdown.stdout, markdown.stdout
        assert "dwd_unrelated" not in markdown.stdout, markdown.stdout
        markdown_output = workspace / "ads-report-run-list.md"
        exported = query(
            "ads_report",
            "--markdown",
            "--output",
            str(markdown_output),
        )
        assert_success(exported)
        assert markdown_output.is_file(), markdown_output
        assert markdown_output.read_text(encoding="utf-8") == markdown.stdout, markdown_output

        assert snapshot_inputs(catalog) == initial_snapshot, "CLI 修改了模型输入目录"

    print("通过：已安装的上游运行清单 CLI 核对闭包、拓扑顺序、依赖边、")
    print("外部来源、循环阻塞、Markdown 导出一致性及模型目录只读性。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
