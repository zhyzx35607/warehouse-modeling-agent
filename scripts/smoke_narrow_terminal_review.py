#!/usr/bin/env python3
"""用隔离安装的正式 CLI 验证窄终端字段变更清单。"""
from __future__ import annotations

import errno
import fcntl
import hashlib
import json
import os
from pathlib import Path
import pty
import shutil
import struct
import subprocess
import sys
import tempfile
import termios
import unicodedata


ROOT = Path(__file__).resolve().parents[1]
PACKAGE_DIRECTORIES = (
    "warehouse_demo",
    "warehouse_modeling",
    "warehouse_modeling_agent",
    "wren_agent",
)
BEFORE_RELATIVE = Path("examples/model_field_changes/narrow_before.json")
AFTER_RELATIVE = Path("examples/model_field_changes/narrow_after.json")
WIDTHS = (48, 80, 120, 160)
TIMEOUT_SECONDS = 300
EXPECTED = (
    (
        "新增",
        "订单明细事实表.客户历史收货地址核验说明及地理编码扩展",
        "—",
        "VARCHAR(3072) CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci",
    ),
    (
        "类型变更",
        "订单明细事实表.客户历史收货地址行政区划编码及收件偏好备注",
        "VARCHAR(2048) CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci",
        "VARCHAR(4096) CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci",
    ),
    (
        "删除",
        "订单明细事实表.待清理的历史地址原始文本归档说明",
        "TEXT CHARACTER SET utf8mb4 COLLATE utf8mb4_bin",
        "—",
    ),
)
LABELS = {
    "  字段：": "field",
    "  类别：": "category",
    "  变更前：": "before",
    "  变更后：": "after",
}
CHANGE_LABELS = {"added": "新增", "removed": "删除", "modified": "类型变更"}


def clean_environment(temporary_directory: Path, cache_directory: Path) -> dict[str, str]:
    build_wheelhouse = os.environ.get("WAREHOUSE_BUILD_WHEELHOUSE")
    environment = {
        name: value
        for name, value in os.environ.items()
        if not name.startswith(("PYTHON", "PIP_"))
        and name not in {"VIRTUAL_ENV", "__PYVENV_LAUNCHER__"}
    }
    environment.update(
        {
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONNOUSERSITE": "1",
            "PIP_CACHE_DIR": str(cache_directory),
            "PIP_CONFIG_FILE": os.devnull,
            "PIP_DISABLE_PIP_VERSION_CHECK": "1",
            "PIP_NO_INPUT": "1",
            "TMPDIR": str(temporary_directory),
            "TEMP": str(temporary_directory),
            "TMP": str(temporary_directory),
        }
    )
    if build_wheelhouse:
        environment["PIP_FIND_LINKS"] = build_wheelhouse
        environment["PIP_NO_INDEX"] = "1"
    return environment


def run_checked(
    command: list[str],
    *,
    cwd: Path,
    environment: dict[str, str],
    logs_directory: Path,
    log_name: str,
) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        command,
        cwd=cwd,
        env=environment,
        text=True,
        capture_output=True,
        check=False,
        timeout=TIMEOUT_SECONDS,
    )
    (logs_directory / f"{log_name}.stdout.log").write_text(result.stdout, encoding="utf-8")
    (logs_directory / f"{log_name}.stderr.log").write_text(result.stderr, encoding="utf-8")
    with (logs_directory / "commands.jsonl").open("a", encoding="utf-8") as command_log:
        command_log.write(
            json.dumps(
                {
                    "command": command,
                    "cwd": str(cwd),
                    "returncode": result.returncode,
                    "stdout_log": f"{log_name}.stdout.log",
                    "stderr_log": f"{log_name}.stderr.log",
                },
                ensure_ascii=False,
            )
            + "\n"
        )
    if result.returncode:
        raise RuntimeError(
            f"命令失败（退出码 {result.returncode}）：{command!r}"
            f"\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    return result


def copy_build_sources(destination: Path) -> None:
    shutil.copy2(ROOT / "pyproject.toml", destination / "pyproject.toml")
    for directory in PACKAGE_DIRECTORIES:
        shutil.copytree(
            ROOT / directory,
            destination / directory,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def display_width(value: str) -> int:
    return sum(
        0
        if unicodedata.combining(character)
        else 2
        if unicodedata.east_asian_width(character) in {"F", "W"}
        else 1
        for character in value
    )


def field_type(field: object) -> str:
    if not isinstance(field, dict):
        return "—"
    value = field.get("type", field.get("data_type"))
    if value is None or not str(value).strip():
        return "未声明"
    return str(value).strip()


def expected_report_rows(report: dict) -> tuple[tuple[str, str, str, str], ...]:
    rows = []
    for change in report["fields"]:
        label = CHANGE_LABELS[change["change"]]
        if change["change"] == "modified":
            assert "type" in change.get("changed_properties", []), change
        rows.append(
            (
                label,
                f"{change['table']}.{change['name']}",
                field_type(change.get("before")),
                field_type(change.get("after")),
            )
        )
    return tuple(rows)


def read_pty(command: list[str], *, cwd: Path, environment: dict[str, str], width: int) -> str:
    master_fd, slave_fd = pty.openpty()
    fcntl.ioctl(slave_fd, termios.TIOCSWINSZ, struct.pack("HHHH", 24, width, 0, 0))
    process = subprocess.Popen(
        command,
        cwd=cwd,
        env=environment,
        stdin=subprocess.DEVNULL,
        stdout=slave_fd,
        stderr=slave_fd,
        close_fds=True,
    )
    os.close(slave_fd)
    output = bytearray()
    try:
        while True:
            try:
                chunk = os.read(master_fd, 4096)
            except OSError as exc:
                if exc.errno == errno.EIO:
                    break
                raise
            if not chunk:
                break
            output.extend(chunk)
        return_code = process.wait(timeout=TIMEOUT_SECONDS)
    finally:
        os.close(master_fd)
        if process.poll() is None:
            process.kill()
            process.wait()
    text = output.decode("utf-8").replace("\r\n", "\n")
    if return_code:
        raise RuntimeError(f"PTY CLI 退出码 {return_code}（宽度 {width}）：\n{text}")
    return text


def parse_narrow_listing(lines: list[str]) -> tuple[tuple[str, str, str, str], ...]:
    rows: list[dict[str, str]] = []
    current: dict[str, str] | None = None
    current_key: str | None = None
    for line in lines:
        if line.startswith("已导出到："):
            break
        matched = next(((prefix, key) for prefix, key in LABELS.items() if line.startswith(prefix)), None)
        if matched:
            if matched[1] == "field":
                if current is not None:
                    rows.append(current)
                current = {}
            assert current is not None, f"字段清单标签前缺少字段行：{line!r}"
            prefix, current_key = matched
            current[current_key] = line[len(prefix) :]
        elif current is not None and line.startswith("    "):
            assert current_key is not None, f"续行缺少关联标签：{line!r}"
            current[current_key] += line[4:]
    if current is not None:
        rows.append(current)
    assert rows and all(set(row) == {"field", "category", "before", "after"} for row in rows), rows
    return tuple((row["category"], row["field"], row["before"], row["after"]) for row in rows)


def parse_wide_listing(lines: list[str]) -> tuple[tuple[str, str, str, str], ...]:
    rows: list[str] = []
    current = ""
    for line in lines:
        if line.startswith("已导出到："):
            break
        if line.startswith(("新增 ", "删除 ", "类型变更 ", "字段修改 ")):
            if current:
                rows.append(current)
            current = line
        elif current and line.startswith("  "):
            current += line[2:]
    if current:
        rows.append(current)
    parsed = []
    for row in rows:
        label, rest = row.split(" ", 1)
        field_name, types = rest.split(" | ", 1)
        before_type, after_type = types.split(" → ", 1)
        parsed.append((label, field_name, before_type, after_type))
    return tuple(parsed)


def main() -> int:
    if Path.cwd().resolve() != ROOT:
        raise RuntimeError(f"请从仓库根目录运行：{ROOT}")
    before_path = ROOT / BEFORE_RELATIVE
    after_path = ROOT / AFTER_RELATIVE
    for input_path in (before_path, after_path):
        if not input_path.is_file():
            raise FileNotFoundError(f"缺少样例文件：{input_path}")

    temporary_base = Path(tempfile.gettempdir()).resolve()
    if temporary_base.is_relative_to(ROOT):
        raise RuntimeError(f"TMPDIR 必须位于仓库之外；当前目录为 {temporary_base}")
    artifacts_root = Path(tempfile.mkdtemp(prefix="wnt-", dir=temporary_base)).resolve()
    build_source = artifacts_root / "src"
    wheelhouse = artifacts_root / "whl"
    virtual_environment = artifacts_root / "venv"
    workspace = artifacts_root / "work"
    fixture_directory = workspace / "in"
    logs_directory = artifacts_root / "logs"
    temporary_directory = artifacts_root / "tmp"
    for directory in (build_source, wheelhouse, fixture_directory, logs_directory, temporary_directory):
        directory.mkdir(parents=True, exist_ok=True)
    environment = clean_environment(temporary_directory, artifacts_root / "cache")
    copy_build_sources(build_source)

    run_checked(
        [sys.executable, "-m", "pip", "wheel", "--no-deps", "--wheel-dir", str(wheelhouse), str(build_source)],
        cwd=artifacts_root,
        environment=environment,
        logs_directory=logs_directory,
        log_name="build-wheel",
    )
    wheels = list(wheelhouse.glob("*.whl"))
    assert len(wheels) == 1, f"预期构建一个真实 wheel，实际为：{wheels}"
    run_checked(
        [sys.executable, "-m", "venv", str(virtual_environment)],
        cwd=workspace,
        environment=environment,
        logs_directory=logs_directory,
        log_name="create-venv",
    )
    scripts_directory = virtual_environment / ("Scripts" if os.name == "nt" else "bin")
    python = scripts_directory / ("python.exe" if os.name == "nt" else "python")
    diff_cli = scripts_directory / (
        "warehouse-model-diff.exe" if os.name == "nt" else "warehouse-model-diff"
    )
    run_checked(
        [str(python), "-m", "pip", "install", "--no-deps", str(wheels[0])],
        cwd=workspace,
        environment=environment,
        logs_directory=logs_directory,
        log_name="install-wheel",
    )
    assert diff_cli.is_file(), f"wheel 没有注册 warehouse-model-diff：{diff_cli}"
    probe_code = (
        "import json; from pathlib import Path; "
        "import warehouse_demo.model_diff as diff; "
        "import warehouse_demo.model_diff_cli as cli; "
        "print(json.dumps([str(Path(diff.__file__).resolve()), "
        "str(Path(cli.__file__).resolve())]))"
    )
    probe = run_checked(
        [str(python), "-I", "-c", probe_code],
        cwd=ROOT,
        environment=environment,
        logs_directory=logs_directory,
        log_name="installed-module-probe",
    )
    module_paths = json.loads(probe.stdout)
    assert len(module_paths) == 2 and all(
        Path(module_path).is_relative_to(virtual_environment) for module_path in module_paths
    ), f"模块并非来自隔离 venv：{module_paths}"

    smoke_before_path = fixture_directory / "before.json"
    smoke_after_path = fixture_directory / "after.json"
    shutil.copy2(before_path, smoke_before_path)
    shutil.copy2(after_path, smoke_after_path)
    source_hashes = (sha256(before_path), sha256(after_path))
    copied_hashes = (sha256(smoke_before_path), sha256(smoke_after_path))
    report_path = artifacts_root / "r.json"
    cli_command = [
        str(diff_cli),
        str(smoke_before_path),
        str(smoke_after_path),
        "--output",
        str(report_path),
    ]
    non_tty = run_checked(
        cli_command,
        cwd=workspace,
        environment=environment,
        logs_directory=logs_directory,
        log_name="cli-json-report",
    )
    assert str(report_path.resolve()) in non_tty.stdout, non_tty.stdout
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["summary"]["fields"]["added"] == 1, report["summary"]
    assert report["summary"]["fields"]["modified"] == 1, report["summary"]
    assert report["summary"]["fields"]["removed"] == 1, report["summary"]
    assert expected_report_rows(report) == EXPECTED, expected_report_rows(report)

    reports: dict[int, str] = {}
    for width in WIDTHS:
        output = read_pty(cli_command, cwd=workspace, environment=environment, width=width)
        output_path = logs_directory / f"terminal-{width}.log"
        output_path.write_text(output, encoding="utf-8")
        lines = output.splitlines()
        assert lines[0] == "字段变更（3 项）：", output
        if width < 120:
            rows = parse_narrow_listing(lines[1:])
        else:
            rows = parse_wide_listing(lines[1:])
        assert rows == EXPECTED, f"宽度 {width} 下字段信息不完整或错配：{rows!r}"
        assert all("…" not in line and "..." not in line for line in lines[: next(
            (index for index, line in enumerate(lines) if line.startswith("已导出到：")), len(lines)
        )]), f"宽度 {width} 的字段清单包含省略标记"
        listing_lines = lines[: next(
            (index for index, line in enumerate(lines) if line.startswith("已导出到：")), len(lines)
        )]
        assert all(display_width(line) <= width for line in listing_lines), (
            f"宽度 {width} 下字段清单发生横向截断："
            f"{[(display_width(line), line) for line in listing_lines if display_width(line) > width]}"
        )
        reports[width] = "\n".join(listing_lines)
    assert len(set(reports.values())) == len(WIDTHS), "终端宽度对应的真实 PTY 输出证据未独立保存"
    assert (sha256(smoke_before_path), sha256(smoke_after_path)) == copied_hashes, (
        "临时输入文件 SHA256 在执行期间发生变化"
    )
    assert (sha256(before_path), sha256(after_path)) == source_hashes, (
        "仓库中的输入样例 SHA256 在执行期间发生变化"
    )

    print("通过：真实 wheel 已安装到隔离 venv，CLI 与比较模块均来自该环境")
    print(f"通过：PTY 宽度 {', '.join(map(str, WIDTHS))} 列下，3 项中文字段、类别及前后类型完整对应且无截断")
    print("通过：真实 JSON 报告字段变更为新增 1、类型修改 1、删除 1")
    print(f"通过：仓库与临时输入 SHA256 未变（before={source_hashes[0]}, after={source_hashes[1]}）")
    print(f"临时证据目录：{artifacts_root}")
    print(f"终端日志：{logs_directory}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"失败：{exc}", file=sys.stderr)
        raise SystemExit(1) from exc
