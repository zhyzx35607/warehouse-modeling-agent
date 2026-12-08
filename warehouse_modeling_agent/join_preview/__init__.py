"""字段可选、可导出 SQL 的 CSV 关联预览。"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from warehouse_modeling_agent.join_workbench.core import (
    _read_csv,
    export_csv,
    join_csv,
)


def preview_csv(
    left_csv_text: str,
    right_csv_text: str,
    left_name: str = "left.csv",
    right_name: str = "right.csv",
    key_pairs: Sequence[Mapping[str, str]] = (),
    join_type: str = "inner",
    output_columns: Sequence[Mapping[str, str]] | None = None,
    **options: Any,
) -> dict[str, Any]:
    """预览两份 CSV 的关联；输出列按来源字段选择，省略时保留全部列。"""
    left_columns, _ = _read_csv(left_csv_text, "Left")
    right_columns, _ = _read_csv(right_csv_text, "Right")
    result = join_csv(
        left_csv_text,
        right_csv_text,
        left_name=left_name,
        right_name=right_name,
        key_pairs=key_pairs,
        join_type=join_type,
        **options,
    )

    available = [
        {"side": "left", "source_column": source, "column": result["columns"][index]}
        for index, source in enumerate(left_columns)
    ] + [
        {
            "side": "right",
            "source_column": source,
            "column": result["columns"][len(left_columns) + index],
        }
        for index, source in enumerate(right_columns)
    ]
    if output_columns is None:
        selected = available
    else:
        if (isinstance(output_columns, (str, bytes))
                or not isinstance(output_columns, Sequence) or not output_columns):
            raise ValueError("请至少选择一个输出字段")
        by_source = {(item["side"], item["source_column"]): item for item in available}
        selected = []
        seen = set()
        for item in output_columns:
            if not isinstance(item, Mapping) or set(item) != {"side", "column"}:
                raise ValueError("每个输出字段都需要来源表和字段名")
            key = (item["side"], item["column"])
            if key not in by_source:
                raise ValueError("输出字段不属于所选数据表")
            if key in seen:
                raise ValueError("输出字段不能重复")
            seen.add(key)
            selected.append(by_source[key])

    result["selected_columns"] = selected
    result["columns"] = [item["column"] for item in selected]

    def project(row: Mapping[str, Any]) -> dict[str, Any]:
        return {item["column"]: row[item["column"]] for item in selected}

    result["rows"] = [project(row) for row in result["rows"]]
    result["preview_rows"] = [project(row) for row in result["preview_rows"]]
    for example in result["expansion_examples"]:
        for match in example["joined_rows"]:
            match["row"] = project(match["row"])
    return result


def export_sql(
    result: Mapping[str, Any],
    left_table: str | None = None,
    right_table: str | None = None,
) -> str:
    """生成可在仓库现有 SQLite 查询入口执行的 SQL。"""
    left_table = _table_name(left_table or result.get("left_name"))
    right_table = _table_name(right_table or result.get("right_name"))
    join_type = result.get("join_type")
    if join_type not in {"left", "inner"}:
        raise ValueError("关联类型必须是 left 或 inner")
    selected = result.get("selected_columns")
    key_pairs = result.get("key_pairs")
    if not isinstance(selected, list) or not selected or not isinstance(key_pairs, list) or not key_pairs:
        raise ValueError("关联结果缺少输出字段或关联字段")

    projection = []
    for item in selected:
        if not isinstance(item, Mapping) or item.get("side") not in {"left", "right"}:
            raise ValueError("关联结果中的输出字段无效")
        alias = "l" if item["side"] == "left" else "r"
        source = _quote_identifier(item.get("source_column"))
        heading = _quote_identifier(item.get("column"))
        projection.append(f"{alias}.{source} AS {heading}")

    # 与关联核心的 str.strip() 保持相同的空白字符语义。
    whitespace = (
        "CHAR(9,10,11,12,13,28,29,30,31,32,133,160,5760,"
        "8192,8193,8194,8195,8196,8197,8198,8199,8200,8201,8202,"
        "8232,8233,8239,8287,12288)"
    )
    conditions = []
    for pair in key_pairs:
        if not isinstance(pair, Mapping):
            raise ValueError("关联字段映射无效")
        left_key = f"l.{_quote_identifier(pair.get('left'))}"
        right_key = f"r.{_quote_identifier(pair.get('right'))}"
        left_value = f"TRIM(CAST({left_key} AS TEXT), {whitespace})"
        right_value = f"TRIM(CAST({right_key} AS TEXT), {whitespace})"
        conditions.append(f"NULLIF({left_value}, '') = NULLIF({right_value}, '')")

    keyword = "LEFT JOIN" if join_type == "left" else "INNER JOIN"
    condition_sql = "\n AND ".join(conditions)
    return (
        f"SELECT {', '.join(projection)}\n"
        f"FROM {_quote_identifier(left_table)} AS l\n"
        f"{keyword} {_quote_identifier(right_table)} AS r\n"
        f"  ON {condition_sql};"
    )


def _table_name(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("请提供查询引擎中的表名")
    value = value.strip()
    return value[:-4] if value.lower().endswith(".csv") else value


def _quote_identifier(value: Any) -> str:
    if not isinstance(value, str) or not value or any(ord(char) < 32 for char in value):
        raise ValueError("SQL 字段名和表名必须是非空文本")
    return '"' + value.replace('"', '""') + '"'


__all__ = ["preview_csv", "export_csv", "export_sql"]
