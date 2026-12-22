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
    left_table = left_table or result.get("left_table") or _table_name(result.get("left_name"))
    right_table = right_table or result.get("right_table") or _table_name(result.get("right_name"))
    join_type = result.get("join_type")
    if join_type not in {"left", "inner"}:
        raise ValueError("关联类型必须是 left 或 inner")
    selected = result.get("selected_columns")
    key_pairs = result.get("key_pairs")
    if not isinstance(selected, list) or not selected or not isinstance(key_pairs, list) or not key_pairs:
        raise ValueError("关联结果缺少输出字段或关联字段")

    projection = []
    expressions = {}
    for item in selected:
        if not isinstance(item, Mapping) or item.get("side") not in {"left", "right"}:
            raise ValueError("关联结果中的输出字段无效")
        alias = "l" if item["side"] == "left" else "r"
        source = _quote_identifier(item.get("source_column"))
        heading = _quote_identifier(item.get("column"))
        expression = f"{alias}.{source}"
        expressions[item["column"]] = expression
        projection.append(f"{expression} AS {heading}")

    # 与关联核心的 str.strip() 保持相同的空白字符语义。
    whitespace = (
        "CHAR(9,10,11,12,13,28,29,30,31,32,133,160,5760,"
        "8192,8193,8194,8195,8196,8197,8198,8199,8200,8201,8202,"
        "8232,8233,8239,8287,12288)"
    )
    group_sql = ""
    if "summary" in result:
        summary = result["summary"]
        if (not isinstance(summary, Mapping)
                or set(summary) != {"group_column", "value_column"}):
            raise ValueError("summary 需要包含 group_column 和 value_column")
        group_column = summary["group_column"]
        value_column = summary["value_column"]
        if (not isinstance(group_column, str) or not isinstance(value_column, str)
                or group_column not in expressions or value_column not in expressions):
            raise ValueError("分组字段和统计字段必须是已选择的输出字段")
        if group_column == value_column or group_column in {"金额合计", "记录数"}:
            raise ValueError("分组字段不能与统计字段或汇总输出名称相同")
        group_expression = expressions[group_column]
        value_expression = expressions[value_column]
        numeric_value = (
            f"CAST(NULLIF(REPLACE(TRIM(CAST({value_expression} AS TEXT), "
            f"{whitespace}), ',', ''), '') AS NUMERIC)"
        )
        projection = [
            f"{group_expression} AS {_quote_identifier(group_column)}",
            f'SUM({numeric_value}) AS "金额合计"',
            'COUNT(*) AS "记录数"',
        ]
        group_sql = f"\nGROUP BY {group_expression}"

    source_filters = result.get("source_filters", {})
    if not isinstance(source_filters, Mapping) or set(source_filters) - {"left", "right"}:
        raise ValueError("来源筛选配置无效")
    left_source = _source_sql(left_table, "l", source_filters.get("left"))
    right_source = _source_sql(right_table, "r", source_filters.get("right"))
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
        f"FROM {left_source}\n"
        f"{keyword} {right_source}\n"
        f"  ON {condition_sql}{group_sql};"
    )


def _source_sql(table: str, alias: str, source_filter: Any) -> str:
    quoted_table = _quote_identifier(table)
    if source_filter is None:
        return f"{quoted_table} AS {alias}"
    if (not isinstance(source_filter, Mapping)
            or set(source_filter) != {"columns", "tuples"}):
        raise ValueError("来源筛选配置无效")
    columns = source_filter["columns"]
    matching_tuples = source_filter["tuples"]
    if (not isinstance(columns, list) or not columns
            or not isinstance(matching_tuples, list)):
        raise ValueError("来源筛选字段和值无效")
    column_sql = ", ".join(_quote_identifier(column) for column in columns)
    values_sql = []
    for values in matching_tuples:
        if not isinstance(values, (list, tuple)) or len(values) != len(columns):
            raise ValueError("来源筛选值与字段数量不一致")
        values_sql.append("(" + ", ".join(_quote_literal(value) for value in values) + ")")
    predicate = f"({column_sql}) IN (VALUES {', '.join(values_sql)})" if values_sql else "0"
    return f"(SELECT * FROM {quoted_table} WHERE {predicate}) AS {alias}"


def _quote_literal(value: Any) -> str:
    if not isinstance(value, str):
        raise ValueError("来源筛选值必须是文本")
    if "\x00" in value:
        return f"CAST(X'{value.encode('utf-8').hex()}' AS TEXT)"
    return "'" + value.replace("'", "''") + "'"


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
