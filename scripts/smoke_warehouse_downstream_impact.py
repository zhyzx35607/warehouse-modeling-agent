#!/usr/bin/env python3
"""通过隔离安装的正式 CLI 验证模型目录的下游影响和只读报告。"""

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
BLUEPRINT = ROOT / "examples" / "downstream_impact" / "blueprint.json"
CATALOG = BLUEPRINT.parent / "catalog"
CLI_NAME = "warehouse-model-downstream-impact"
TIMEOUT_SECONDS = 120
DEFAULT_KEYS = {"table", "upstream", "downstream", "unresolved"}
EXPECTED_DOWNSTREAM = ["ads_summary", "dws_daily", "dws_region", "ads_report"]
EXPECTED_REVIEW_ORDER = [
    "dwd_orders",
    "dws_daily",
    "dws_region",
    "ads_summary",
    "ads_report",
]
EXPECTED_UNRESOLVED = {
    "table": "ads_summary",
    "source": "missing_calendar",
    "reason": "unknown_source_table",
}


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


def assert_success(result: subprocess.CompletedProcess[str]) -> None:
    assert result.returncode == 0, (
        result.returncode,
        result.stdout,
        result.stderr,
    )
    assert result.stderr == "", result.stderr


def read_report(result: subprocess.CompletedProcess[str]) -> dict:
    try:
        report = json.loads(result.stdout)
    except json.JSONDecodeError as error:
        raise AssertionError(f"正式 CLI 未输出 JSON：{result.stdout!r}") from error
    assert isinstance(report, dict), report
    return report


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
        snapshot[str(path.relative_to(directory))] = (
            kind,
            hashlib.sha256(content).hexdigest(),
        )
    return snapshot


def assert_unknown(result: subprocess.CompletedProcess[str]) -> None:
    assert result.returncode == 2, (
        result.returncode,
        result.stdout,
        result.stderr,
    )
    diagnostic = f"{result.stdout}\n{result.stderr}"
    assert "missing_model" in diagnostic, diagnostic
    assert any(term in diagnostic for term in ("不存在", "未知", "未找到", "模型")), diagnostic
    assert result.stdout == "", result.stdout
    assert result.stderr == "错误：模型表不存在：missing_model\n", result.stderr


def verify_catalog_report(report: dict, provenance: dict[str, dict[str, str]]) -> None:
    assert report["table"]["name"] == "dwd_orders", report
    assert [item["name"] for item in report["upstream"]] == ["ods_orders"], report
    assert [item["name"] for item in report["downstream"]] == EXPECTED_DOWNSTREAM, report
    assert report["review_order"] == EXPECTED_REVIEW_ORDER, report
    downstream = {item["name"]: item for item in report["downstream"]}
    expected_paths = {
        "dws_daily": ["dwd_orders", "dws_daily"],
        "dws_region": ["dwd_orders", "dws_region"],
        "ads_summary": ["dwd_orders", "ads_summary"],
        "ads_report": ["dwd_orders", "ads_summary", "ads_report"],
    }
    for name, dependency_path in expected_paths.items():
        assert downstream[name]["path"] == dependency_path, downstream[name]
        assert downstream[name]["distance"] == len(dependency_path) - 1, downstream[name]
        assert downstream[name]["direct"] is (len(dependency_path) == 2), downstream[name]

    related = [report["table"], *report["upstream"], *report["downstream"]]
    for item in related:
        expected = provenance[item["name"]]
        assert item["model_path"] == expected["model_path"], item
        assert item["definition_path"] == expected["definition_path"], item
    assert report["provenance"] == {
        item["name"]: provenance[item["name"]] for item in related
    }, report
    assert report["table"]["source"] == "ods_orders", report
    assert report["upstream"][0]["source"] == "orders", report
    assert downstream["ads_summary"]["source"] == "dwd_orders", downstream
    assert downstream["ads_report"]["source"] == "ads_summary", downstream

    expected_edges = {
        ("ods_orders", "dwd_orders", "source"),
        ("dwd_orders", "dws_daily", "source"),
        ("dwd_orders", "dws_region", "source"),
        ("dwd_orders", "ads_summary", "source"),
        ("dws_daily", "ads_summary", "depends_on"),
        ("dws_region", "ads_summary", "depends_on"),
        ("ads_summary", "ads_report", "source"),
        ("dws_region", "ads_report", "depends_on"),
    }
    assert {
        (edge["source"], edge["target"], edge["via"]) for edge in report["edges"]
    } == expected_edges, report
    assert len(report["edges"]) == len(expected_edges), report
    assert report["unresolved"] == [EXPECTED_UNRESOLVED], report
    assert report["unresolved_references"] == [
        {**EXPECTED_UNRESOLVED, "via": "depends_on"}
    ], report
    assert report["cycles"] == [], report
    assert report["blocked"] == [], report
    assert report["analysis"]["level"] == "model", report
    assert report["analysis"]["complete"] is False, report
    assert report["analysis"]["in_scope_unresolved"] == 1, report
    assert report["analysis"]["out_of_scope_unresolved"] == 0, report


def main() -> int:
    if not BLUEPRINT.is_file():
        raise FileNotFoundError(f"缺少合成下游影响示例：{BLUEPRINT}")
    if not CATALOG.is_dir():
        raise FileNotFoundError(f"缺少模型目录示例：{CATALOG}")

    temporary_root = Path(os.environ.get("TMPDIR") or tempfile.gettempdir()).resolve()
    with tempfile.TemporaryDirectory(
        prefix="warehouse-downstream-impact-smoke-",
        dir=temporary_root,
    ) as temporary_directory:
        temporary_path = Path(temporary_directory).resolve()
        assert not temporary_path.is_relative_to(ROOT), temporary_path
        environment = clean_environment(temporary_path)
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
            environment,
            temporary_path,
        )
        if build.returncode:
            raise RuntimeError(
                f"项目 wheel 构建失败，退出码 {build.returncode}\n"
                f"stdout:\n{build.stdout}\nstderr:\n{build.stderr}"
            )
        wheels = list(wheelhouse.glob("*.whl"))
        assert len(wheels) == 1, f"预期构建一个项目 wheel，实际为：{wheels}"

        virtual_environment = temporary_path / "venv"
        venv.EnvBuilder(with_pip=True, system_site_packages=False).create(virtual_environment)
        scripts_directory = virtual_environment / "bin"
        python = scripts_directory / "python"
        cli = scripts_directory / CLI_NAME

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

        assert cli.is_file() and os.access(cli, os.X_OK), cli
        import_check = run_command(
            [
                str(python),
                "-I",
                "-B",
                "-c",
                "import importlib, json, sys, sysconfig\n"
                "modules = ('warehouse_demo.model_downstream_impact_cli', "
                "'warehouse_demo.model_catalog', 'warehouse_demo.model_dependencies')\n"
                "print(json.dumps({'prefix': sys.prefix, 'base_prefix': sys.base_prefix, "
                "'purelib': sysconfig.get_path('purelib'), 'modules': "
                "{name: importlib.import_module(name).__file__ for name in modules}}))",
            ],
            environment,
            temporary_path,
        )
        assert_success(import_check)
        installation = read_report(import_check)
        assert Path(installation["prefix"]).resolve() == virtual_environment, installation
        assert installation["prefix"] != installation["base_prefix"], installation
        purelib = Path(installation["purelib"]).resolve()
        assert purelib.is_relative_to(virtual_environment), installation
        for module_path in installation["modules"].values():
            imported_path = Path(module_path).resolve()
            assert imported_path.is_relative_to(purelib), installation
            assert not imported_path.is_relative_to(ROOT), installation
            assert not imported_path.is_relative_to(source), installation

        fixtures = temporary_path / "fixtures"
        fixtures.mkdir()
        blueprint = fixtures / "blueprint.json"
        shutil.copy2(BLUEPRINT, blueprint)
        catalog = fixtures / "catalog"
        shutil.copytree(CATALOG, catalog)
        provenance = {}
        for definition in sorted(catalog.glob("*.json")):
            model = json.loads(definition.read_text(encoding="utf-8"))
            model_path = (catalog / model["path"]).resolve()
            assert model_path.is_relative_to(catalog), model_path
            model_path.parent.mkdir(parents=True, exist_ok=True)
            model_path.write_text("SELECT 1 AS order_id;\n", encoding="utf-8")
            provenance[model["name"]] = {
                "model_path": model["path"],
                "definition_path": str(definition),
            }
        assert len(provenance) == 10, provenance
        original_inputs = snapshot_inputs(fixtures)

        def query(
            model_path: Path,
            table: str,
            *arguments: str,
            expect_success: bool = True,
        ) -> subprocess.CompletedProcess[str]:
            try:
                result = run_command(
                    [str(cli), str(model_path), table, *arguments],
                    environment,
                    temporary_path,
                )
            finally:
                assert snapshot_inputs(fixtures) == original_inputs, (
                    "CLI 修改了输入 JSON、SQL 文件或目录成员"
                )
            if expect_success:
                assert_success(result)
            return result

        success = query(blueprint, "dwd_orders", "--json")
        print(success.stdout, end="")
        report = read_report(success)
        assert set(report) == DEFAULT_KEYS, report

        assert report["table"]["name"] == "dwd_orders", report
        downstream = {item["name"]: item for item in report["downstream"]}
        assert [item["name"] for item in report["downstream"]] == ["dws_orders", "ads_orders"], report
        assert downstream["dws_orders"]["distance"] == 1, downstream
        assert downstream["ads_orders"]["distance"] == 2, downstream

        human = query(blueprint, "dwd_orders")
        assert "下游模型（2 项）：" in human.stdout, human.stdout
        assert "dws_orders（层级：DWS，来源：dwd_orders，距离：1）" in human.stdout, human.stdout
        assert "ads_orders（层级：ADS，来源：dws_orders，距离：2）" in human.stdout, human.stdout
        print(human.stdout, end="")

        leaf = query(blueprint, "ads_orders", "--json")
        assert read_report(leaf)["downstream"] == [], leaf.stdout

        ods = query(blueprint, "ods_orders", "--json")
        ods_report = read_report(ods)
        assert ods_report["table"]["name"] == "ods_orders", ods_report
        assert [item["name"] for item in ods_report["downstream"]] == [
            "dwd_orders",
            "dws_orders",
            "ads_orders",
        ], ods_report
        assert [item["distance"] for item in ods_report["downstream"]] == [1, 2, 3], ods_report

        standalone = query(blueprint, "standalone_model", "--json")
        standalone_report = read_report(standalone)
        assert standalone_report["table"]["name"] == "standalone_model", standalone_report
        assert standalone_report["downstream"] == [], standalone_report

        unknown = query(blueprint, "missing_model", "--json", expect_success=False)
        assert_unknown(unknown)
        print(unknown.stderr, end="", file=sys.stderr)

        basic = query(catalog, "dwd_orders", "--json")
        basic_report = read_report(basic)
        assert set(basic_report) == DEFAULT_KEYS, basic_report
        assert [item["name"] for item in basic_report["downstream"]] == EXPECTED_DOWNSTREAM, basic_report
        assert basic_report["unresolved"] == [EXPECTED_UNRESOLVED], basic_report

        detailed = query(catalog, "dwd_orders", "--json", "--details")
        detailed_report = read_report(detailed)
        verify_catalog_report(detailed_report, provenance)
        repeated = query(catalog, "dwd_orders", "--json", "--details")
        assert repeated.stdout == detailed.stdout, (repeated.stdout, detailed.stdout)

        catalog_human = query(catalog, "dwd_orders")
        for expected in (
            "直接下游",
            "间接下游",
            "建议复核顺序",
            "依赖依据",
            "dwd_orders → ads_summary → ads_report",
            "missing_calendar",
            "不等于没有影响",
            *EXPECTED_DOWNSTREAM,
            provenance["ads_summary"]["model_path"],
            provenance["ads_summary"]["definition_path"],
        ):
            assert expected in catalog_human.stdout, (expected, catalog_human.stdout)

        markdown = query(catalog, "dwd_orders", "--markdown")
        assert markdown.stdout.startswith("# "), markdown.stdout
        for expected in (
            "- [ ]",
            "直接下游",
            "间接下游",
            "建议复核顺序",
            "missing_calendar",
            *EXPECTED_REVIEW_ORDER,
            provenance["ads_summary"]["model_path"],
            provenance["ads_summary"]["definition_path"],
        ):
            assert expected in markdown.stdout, (expected, markdown.stdout)

        output = temporary_path / "output"
        for arguments, filename, expected_content in (
            (("--markdown",), "impact.md", markdown.stdout),
            (("--json",), "impact-basic.json", basic.stdout),
            (("--json", "--details"), "impact.json", detailed.stdout),
            ((), "impact.txt", catalog_human.stdout),
        ):
            output_path = output / filename
            exported = query(
                catalog, "dwd_orders", *arguments, "--output", str(output_path)
            )
            assert exported.stdout == "", exported.stdout
            assert output_path.read_text(encoding="utf-8") == expected_content, output_path

        catalog_standalone = query(catalog, "standalone_model", "--json", "--details")
        isolated_report = read_report(catalog_standalone)
        assert isolated_report["table"]["name"] == "standalone_model", isolated_report
        assert isolated_report["upstream"] == [], isolated_report
        assert isolated_report["downstream"] == [], isolated_report
        assert isolated_report["unresolved"] == [], isolated_report
        assert isolated_report["review_order"] == ["standalone_model"], isolated_report
        assert isolated_report["unresolved_references"] == [
            {**EXPECTED_UNRESOLVED, "via": "depends_on"}
        ], isolated_report
        assert isolated_report["analysis"]["out_of_scope_unresolved"] == 1, isolated_report
        isolated_human = query(catalog, "standalone_model")
        assert "无已知下游" in isolated_human.stdout, isolated_human.stdout
        assert "未解析引用" in isolated_human.stdout, isolated_human.stdout
        assert "不等于没有影响" in isolated_human.stdout, isolated_human.stdout

        cycle = query(catalog, "cycle_a", "--json", "--details")
        cycle_report = read_report(cycle)
        assert {item["name"] for item in cycle_report["downstream"]} == {
            "cycle_b", "cycle_report"
        }, cycle_report
        assert cycle_report["cycles"] == [["cycle_a", "cycle_b", "cycle_a"]], cycle_report
        assert cycle_report["blocked"] == ["cycle_a", "cycle_b", "cycle_report"], cycle_report
        assert cycle_report["review_order"] == [], cycle_report
        assert cycle_report["analysis"]["level"] == "model", cycle_report
        assert cycle_report["analysis"]["complete"] is False, cycle_report
        cycle_human = query(catalog, "cycle_a")
        for expected in ("循环依赖", "受循环阻塞", "cycle_a", "cycle_b", "cycle_report"):
            assert expected in cycle_human.stdout, (expected, cycle_human.stdout)

        catalog_unknown = query(
            catalog, "missing_model", "--json", expect_success=False
        )
        assert_unknown(catalog_unknown)

    print("通过：正式下游影响 CLI 已核对 dwd_orders 的直接及多层下游、")
    print("ods_orders 的三级下游、目录分叉合流、最短路径、拓扑顺序与来源；")
    print("并核对 Markdown/JSON/中文导出、孤立/未知/未知引用/循环，以及输入哈希不变。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
