import pytest

from warehouse_demo.model_diff import compare_models
from warehouse_demo.model_migration_preview import build_migration_preview


def model(*tables, relationships=()):
    return {"tables": list(tables), "relationships": list(relationships)}


def test_preview_renders_field_add_type_change_and_destructive_drop():
    report = compare_models(
        model({
            "name": "orders",
            "columns": [
                {"name": "legacy_code", "type": "text"},
                {"name": "amount", "type": "numeric(12, 2)"},
            ],
        }),
        model({
            "name": "orders",
            "columns": [
                {"name": "new_flag", "type": "boolean", "nullable": False},
                {"name": "amount", "type": "numeric(18, 2)"},
            ],
        }),
    )

    preview = build_migration_preview(report)

    assert preview["sql"] == (
        'ALTER TABLE "orders" ADD COLUMN "new_flag" BOOLEAN NOT NULL;\n'
        "-- 审阅提示：请确认现有数据可转换为新类型；必要时补充 USING 表达式。\n"
        'ALTER TABLE "orders" ALTER COLUMN "amount" TYPE NUMERIC(18, 2);\n'
        "-- 破坏性操作：此语句将永久删除字段及其数据，请确认备份后再执行。\n"
        'ALTER TABLE "orders" DROP COLUMN "legacy_code";'
    )
    assert preview["destructive_operations"] == [
        "删除字段 orders.legacy_code（将永久删除该字段中的数据）"
    ]
    assert any("新增非空字段" in warning for warning in preview["warnings"])
    assert any("类型" in statement for statement in preview["sql"].splitlines())


def test_preview_escapes_double_quotes_in_table_and_field_identifiers():
    report = compare_models(
        model({"name": 'odd"table', "columns": []}),
        model({
            "name": 'odd"table',
            "columns": [{"name": 'new"field', "type": "varchar(32)"}],
        }),
    )

    preview = build_migration_preview(report)

    assert preview["sql"] == (
        'ALTER TABLE "odd""table" ADD COLUMN "new""field" VARCHAR(32);'
    )


def test_preview_normalizes_string_type_to_postgresql_text():
    report = compare_models(
        model({"name": "orders", "columns": []}),
        model({
            "name": "orders",
            "columns": [{"name": "note", "type": "string"}],
        }),
    )

    preview = build_migration_preview(report)

    assert preview["sql"] == 'ALTER TABLE "orders" ADD COLUMN "note" TEXT;'


def test_preview_rejects_untrusted_type_expressions():
    report = compare_models(
        model({"name": "orders", "columns": []}),
        model({
            "name": "orders",
            "columns": [{"name": "payload", "type": "TEXT); DROP TABLE users; --"}],
        }),
    )

    with pytest.raises(ValueError, match="unsupported PostgreSQL type"):
        build_migration_preview(report)


def test_preview_rejects_control_characters_in_identifiers():
    report = compare_models(
        model({"name": "orders", "columns": []}),
        model({
            "name": "orders",
            "columns": [{"name": 'note\nDROP TABLE users;--', "type": "text"}],
        }),
    )

    with pytest.raises(ValueError, match="field identifier"):
        build_migration_preview(report)


def test_preview_warns_and_avoids_field_sql_for_table_and_relationship_changes():
    report = compare_models(
        model(
            {"name": "orders", "columns": [{"name": "id", "type": "integer"}]},
            relationships=[{
                "name": "orders_customer",
                "source_table": "orders",
                "source_columns": ["customer_id"],
                "target_table": "customers",
                "target_columns": ["id"],
            }],
        ),
        model(
            {
                "name": "orders",
                "columns": [{"name": "id", "type": "integer"}],
            },
            {"name": "new_table", "columns": [{"name": "value", "type": "text"}]},
            relationships=[{
                "name": "orders_customer",
                "source_table": "orders",
                "source_columns": ["customer_id"],
                "target_table": "customers",
                "target_columns": ["customer_id"],
            }],
        ),
    )

    preview = build_migration_preview(report)

    assert preview["sql"] == ""
    assert preview["destructive_operations"] == []
    assert any("表级变更暂不生成迁移 SQL" in warning for warning in preview["warnings"])
    assert any("关系变更" in warning and "未生成 SQL" in warning for warning in preview["warnings"])


def test_preview_rejects_invalid_report_shape():
    with pytest.raises(TypeError, match="report must be a mapping"):
        build_migration_preview([])
