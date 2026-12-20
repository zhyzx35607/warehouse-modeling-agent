import json
import sqlite3

import pytest

from warehouse_modeling_agent.model_export import (
    build_field_dictionary,
    render_create_table_sql,
    render_ordered_create_table_sql,
    render_dictionary_json,
    render_dictionary_markdown,
)


def _model():
    return {
        "name": '销售"汇总',
        "description": "每日销售主题模型",
        "fields": [
            {
                "name": "订单编号",
                "type": "BIGINT",
                "comment": "订单唯一标识",
                "source_table": "订单",
                "source_column": "id",
                "primary_key": True,
            },
            {
                "name": "销售额",
                "dtype": "DECIMAL(12, 2)",
                "description": "含税销售额 | 人民币",
                "source_expr": "SUM(订单明细.amount)",
                "nullable": False,
            },
        ],
        "relationships": [
            {
                "left_table": "订单",
                "right_table": "客户",
                "join_type": "left join",
                "keys": [{"left_column": "customer_id", "right_column": "id"}],
                "note": "客户名称用于展示",
            },
            {
                "left_table": "订单",
                "right_table": "客户地址",
                "join_type": "INNER",
                "keys": [
                    {"left_column": "province", "right_column": "province"},
                    {"left_column": "city", "right_column": "city"},
                ],
            },
        ],
    }


def test_builds_json_safe_dictionary_preserving_chinese_names_lineage_and_joins():
    dictionary = build_field_dictionary(_model())

    assert dictionary["name"] == '销售"汇总'
    assert dictionary["fields"] == [
        {
            "name": "订单编号",
            "type": "BIGINT",
            "comment": "订单唯一标识",
            "source_table": "订单",
            "source_column": "id",
            "source_expr": "",
            "nullable": False,
            "primary_key": True,
        },
        {
            "name": "销售额",
            "type": "DECIMAL(12, 2)",
            "comment": "含税销售额 | 人民币",
            "source_table": "",
            "source_column": "",
            "source_expr": "SUM(订单明细.amount)",
            "nullable": False,
            "primary_key": False,
        },
    ]
    assert [join["join_type"] for join in dictionary["relationships"]] == ["LEFT", "INNER"]
    assert len(dictionary["relationships"]) == 2

    encoded = render_dictionary_json(_model())
    assert "销售额" in encoded
    assert json.loads(encoded) == dictionary


def test_renders_markdown_field_sources_notes_and_relationships_without_losing_duplicates():
    markdown = render_dictionary_markdown(_model())

    assert '# 销售"汇总' in markdown
    assert "含税销售额 \\| 人民币" in markdown
    assert "订单.id" in markdown
    assert "SUM(订单明细.amount)" in markdown
    assert "订单 LEFT JOIN 客户 ON customer_id = id；客户名称用于展示" in markdown
    assert "订单 INNER JOIN 客户地址 ON province = province AND city = city" in markdown


def test_create_table_sql_is_quoted_executable_and_includes_nullability_and_keys():
    sql = render_create_table_sql(_model())
    connection = sqlite3.connect(":memory:")
    connection.execute(sql)
    connection.execute(
        'INSERT INTO "销售""汇总" ("订单编号", "销售额") VALUES (?, ?)',
        (17, 28.5),
    )

    assert connection.execute('SELECT "订单编号", "销售额" FROM "销售""汇总"').fetchone() == (17, 28.5)
    assert '"订单编号" BIGINT NOT NULL' in sql
    assert '"销售额" DECIMAL(12, 2) NOT NULL' in sql
    assert 'PRIMARY KEY ("订单编号")' in sql


def test_empty_fields_are_valid_in_dictionary_but_cannot_produce_create_table_sql():
    model = {"name": "空模型", "fields": []}

    assert build_field_dictionary(model)["fields"] == []
    assert "（暂无字段）" in render_dictionary_markdown(model)
    with pytest.raises(ValueError, match="至少需要一个字段"):
        render_create_table_sql(model)


def test_create_table_sql_treats_dots_as_literal_identifier_characters():
    model = {"name": "sales.daily", "fields": [{"name": "customer.id"}]}
    sql = render_create_table_sql(model)

    with sqlite3.connect(":memory:") as connection:
        connection.execute(sql)
        connection.execute('INSERT INTO "sales.daily" ("customer.id") VALUES (?)', ("c1",))
        assert connection.execute('SELECT "customer.id" FROM "sales.daily"').fetchone() == ("c1",)


def test_ordered_create_table_sql_orders_dependencies_and_keeps_ready_input_order():
    models = [
        {"name": "dependent", "depends_on": ["base"], "fields": [{"name": "id"}]},
        {"name": "independent", "fields": [{"name": "id"}]},
        {"name": "base", "depends_on": ["external_source"], "fields": [{"name": "id"}]},
    ]

    sql = render_ordered_create_table_sql(models)

    names = [
        '"independent"',
        '"base"',
        '"dependent"',
    ]
    assert [sql.index(name) for name in names] == sorted(sql.index(name) for name in names)
    assert sql.count("CREATE TABLE IF NOT EXISTS") == 3
    assert "FOREIGN KEY" not in sql


def test_ordered_create_table_sql_ignores_join_relationships_for_ordering():
    models = [
        {
            "name": "first",
            "fields": [{"name": "id"}],
            "relationships": [
                {
                    "left_table": "first",
                    "right_table": "second",
                    "keys": [{"left_column": "id", "right_column": "id"}],
                }
            ],
        },
        {"name": "second", "fields": [{"name": "id"}]},
    ]

    sql = render_ordered_create_table_sql(models)

    assert sql.index('"first"') < sql.index('"second"')


def test_ordered_create_table_sql_reports_dependency_cycles_by_model_name():
    models = [
        {"name": "alpha", "depends_on": ["beta"], "fields": [{"name": "id"}]},
        {"name": "beta", "depends_on": ["alpha"], "fields": [{"name": "id"}]},
    ]

    with pytest.raises(ValueError, match="模型依赖形成循环.*alpha.*beta.*alpha"):
        render_ordered_create_table_sql(models)


@pytest.mark.parametrize(
    ("models", "message"),
    [
        ([{"name": "same", "fields": [{"name": "id"}]}, {"name": "SAME", "fields": [{"name": "id"}]}], "重复"),
        ([{"name": "bad", "depends_on": "base", "fields": [{"name": "id"}]}], "depends_on"),
    ],
)
def test_ordered_create_table_sql_rejects_ambiguous_or_invalid_dependencies(models, message):
    with pytest.raises(ValueError, match=message):
        render_ordered_create_table_sql(models)


@pytest.mark.parametrize(
    ("model", "message"),
    [
        ({"name": "dup", "fields": [{"name": "ID"}, {"name": "id"}]}, "不能重复"),
        ({"name": "bad", "fields": [{"name": "x", "type": "TEXT); DROP TABLE x;--"}]}, "类型无效"),
        (
            {
                "name": "bad",
                "fields": [],
                "relationships": [{"left_table": "a", "right_table": "b", "keys": []}],
            },
            "至少需要一组关联字段",
        ),
    ],
)
def test_rejects_invalid_dictionary_metadata(model, message):
    with pytest.raises(ValueError, match=message):
        build_field_dictionary(model)


def test_preserves_duplicate_relationships():
    model = {
        "name": "重复关联",
        "fields": [],
        "relationships": [
            {
                "left_table": "a",
                "right_table": "b",
                "keys": [{"left_column": "id", "right_column": "id"}],
            },
            {
                "left_table": "A",
                "right_table": "B",
                "keys": [{"left_column": "ID", "right_column": "ID"}],
            },
        ],
    }

    dictionary = build_field_dictionary(model)

    assert len(dictionary["relationships"]) == 2
