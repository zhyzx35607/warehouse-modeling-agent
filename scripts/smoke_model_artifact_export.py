#!/usr/bin/env python3
"""通过真实 CLI 验证字段字典 JSON、Markdown 与建表 SQL 导出。"""
from __future__ import annotations

import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]


def create_source_table(database_path: Path) -> list[dict[str, object]]:
    connection = sqlite3.connect(database_path)
    try:
        connection.executescript(
            """
            CREATE TABLE source_orders (
                order_id INTEGER NOT NULL PRIMARY KEY,
                customer_name TEXT NOT NULL,
                order_total DECIMAL(10, 2),
                created_at TEXT
            );
            """
        )
        connection.executemany(
            "INSERT INTO source_orders VALUES (?, ?, ?, ?)",
            [
                (1001, "Ada Lovelace", 125.50, "2026-12-01"),
                (1002, "王小明", 80.00, "2026-12-02"),
            ],
        )
        row_count = connection.execute(
            "SELECT COUNT(*) FROM source_orders"
        ).fetchone()[0]
        assert row_count == 2, f"源 SQLite 表行数不符合预期：{row_count}"

        return [
            {
                "name": name,
                "type": declared_type or "TEXT",
                "comment": f"来自 SQLite 表 source_orders 的 {name} 字段。",
                "source_table": "source_orders",
                "source_column": name,
                "nullable": not bool(not_null),
                "primary_key": bool(primary_key_position),
            }
            for _, name, declared_type, not_null, _, primary_key_position
            in connection.execute('PRAGMA table_info("source_orders")')
        ]
    finally:
        connection.close()


def run_export(input_path: Path, output_path: Path, artifact_format: str) -> None:
    command = [
        sys.executable,
        "-m",
        "warehouse_modeling_agent.model_export",
        str(input_path),
        "--format",
        artifact_format,
        "--output",
        str(output_path),
    ]
    result = subprocess.run(
        command,
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=False,
    )
    if result.returncode:
        raise RuntimeError(
            f"{artifact_format} 导出失败（退出码 {result.returncode}）："
            f"\nstdout: {result.stdout}\nstderr: {result.stderr}"
        )
    if not output_path.is_file() or not output_path.read_text(encoding="utf-8").strip():
        raise RuntimeError(f"{artifact_format} 导出没有生成有效文件：{output_path}")


def markdown_field_names(markdown: str) -> list[str]:
    separator = "| --- | --- | --- | --- |"
    assert separator in markdown, "Markdown 字段表缺少表头分隔线"
    field_table = markdown.split(separator, maxsplit=1)[1].split("\n\n", maxsplit=1)[0]
    return [
        line.strip().strip("|").split("|", maxsplit=1)[0].strip()
        for line in field_table.splitlines()
        if line.startswith("|")
    ]


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="model-artifact-export-smoke-") as directory:
        temporary_directory = Path(directory)
        source_database = temporary_directory / "source.sqlite"
        destination_database = temporary_directory / "generated.sqlite"
        input_path = temporary_directory / "model.json"
        json_path = temporary_directory / "dictionary.json"
        markdown_path = temporary_directory / "dictionary.md"
        sql_path = temporary_directory / "create_table.sql"

        fields = create_source_table(source_database)
        model = {
            "name": "exported_orders",
            "description": "从临时 SQLite 源表导出的订单模型。",
            "fields": fields,
            "relationships": [],
        }
        input_path.write_text(
            json.dumps(model, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

        for artifact_format, output_path in (
            ("json", json_path),
            ("markdown", markdown_path),
            ("sql", sql_path),
        ):
            run_export(input_path, output_path, artifact_format)

        expected_field_names = [field["name"] for field in fields]
        dictionary = json.loads(json_path.read_text(encoding="utf-8"))
        json_field_names = [field["name"] for field in dictionary["fields"]]
        assert dictionary["name"] == model["name"]
        assert json_field_names == expected_field_names, json_field_names

        markdown = markdown_path.read_text(encoding="utf-8")
        assert markdown.startswith("# exported_orders\n"), "Markdown 模型标题不正确"
        markdown_names = markdown_field_names(markdown)
        assert markdown_names == expected_field_names, markdown_names

        sql = sql_path.read_text(encoding="utf-8")
        assert "CREATE TABLE IF NOT EXISTS \"exported_orders\"" in sql
        destination = sqlite3.connect(destination_database)
        try:
            destination.executescript(sql)
            sql_schema = destination.execute(
                'PRAGMA table_info("exported_orders")'
            ).fetchall()
        finally:
            destination.close()
        sql_field_names = [column[1] for column in sql_schema]
        assert sql_field_names == expected_field_names, sql_field_names

        field_counts = {
            "SQLite source": len(fields),
            "JSON": len(json_field_names),
            "Markdown": len(markdown_names),
            "SQL": len(sql_field_names),
        }
        assert len(set(field_counts.values())) == 1, field_counts

    print(
        "通过：真实模块 CLI 导出 JSON、Markdown 与 SQL；"
        f"字段数一致（{len(expected_field_names)}），生成 SQL 可在独立 SQLite 数据库执行。"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
