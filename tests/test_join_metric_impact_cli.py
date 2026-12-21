from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from warehouse_modeling_agent.join_metric_impact.cli import main


ORDERS = """order_id,customer_id,amount
1,C1,100
2,C2,50
3,C9,30
"""

CUSTOMERS = """customer_id,customer_name,score
C1,Customer one,7
C1,Customer one duplicate,8
C2,Customer two,3
C3,Customer three,5
"""


def _blueprint(relationship: dict | None = None) -> dict:
    return {
        "tables": [
            {
                "name": "orders",
                "layer": "ODS",
                "source": "orders",
                "columns": [
                    {"name": "order_id", "type": "text"},
                    {"name": "customer_id", "type": "text"},
                    {"name": "amount", "type": "integer"},
                ],
            },
            {
                "name": "customers",
                "layer": "ODS",
                "source": "customers",
                "columns": [
                    {"name": "customer_id", "type": "text"},
                    {"name": "customer_name", "type": "text"},
                    {"name": "score", "type": "integer"},
                ],
            },
        ],
        "relationships": [
            relationship
            or {
                "name": "orders_customers",
                "source_table": "orders",
                "source_columns": ["customer_id"],
                "target_table": "customers",
                "target_columns": ["customer_id"],
            }
        ],
    }


def _write_inputs(tmp_path: Path, model: dict | None = None) -> tuple[Path, Path, Path]:
    left_path = tmp_path / "orders.csv"
    right_path = tmp_path / "customers.csv"
    model_path = tmp_path / "model.json"
    left_path.write_text(ORDERS, encoding="utf-8")
    right_path.write_text(CUSTOMERS, encoding="utf-8")
    model_path.write_text(
        json.dumps(model or _blueprint(), ensure_ascii=False), encoding="utf-8"
    )
    return left_path, right_path, model_path


@pytest.mark.parametrize(
    ("join_type", "joined_row_count", "joined_sum"),
    [("left", 4, 280), ("inner", 3, 250)],
)
def test_named_model_relation_exports_sql_that_runs_in_sqlite(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    join_type: str,
    joined_row_count: int,
    joined_sum: int,
):
    left_path, right_path, model_path = _write_inputs(tmp_path)
    report_path = tmp_path / "report.json"
    sql_path = tmp_path / "verify.sql"

    exit_code = main(
        [
            str(left_path),
            str(right_path),
            "--model",
            str(model_path),
            "--relation",
            "orders_customers",
            "--measure",
            "left:amount",
            "--join-type",
            join_type,
            "--report-out",
            str(report_path),
            "--sql-out",
            str(sql_path),
        ]
    )

    captured = capsys.readouterr()
    assert exit_code == 0, captured.err
    report = json.loads(captured.out)
    assert report["join_type"] == join_type
    assert report["key_pairs"] == [{"left": "customer_id", "right": "customer_id"}]
    assert report["joined"] == {"row_count": joined_row_count, "sum": joined_sum}
    assert json.loads(report_path.read_text(encoding="utf-8")) == report
    assert report["verification_sql"] == sql_path.read_text(encoding="utf-8").strip()

    connection = sqlite3.connect(":memory:")
    try:
        connection.executescript(
            "CREATE TABLE orders (order_id TEXT, customer_id TEXT, amount TEXT);"
            "CREATE TABLE customers (customer_id TEXT, customer_name TEXT, score TEXT);"
        )
        connection.executemany(
            "INSERT INTO orders VALUES (?, ?, ?)",
            [("1", "C1", "100"), ("2", "C2", "50"), ("3", "C9", "30")],
        )
        connection.executemany(
            "INSERT INTO customers VALUES (?, ?, ?)",
            [
                ("C1", "Customer one", "7"),
                ("C1", "Customer one duplicate", "8"),
                ("C2", "Customer two", "3"),
                ("C3", "Customer three", "5"),
            ],
        )
        assert connection.execute(sql_path.read_text(encoding="utf-8")).fetchone() == (
            joined_row_count,
            joined_sum,
        )
    finally:
        connection.close()


def test_model_accepts_legacy_singular_relationship_columns(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    relationship = {
        "name": "orders_customers_legacy",
        "source_table": "orders",
        "source_column": "customer_id",
        "target_table": "customers",
        "target_column": "customer_id",
    }
    left_path, right_path, model_path = _write_inputs(
        tmp_path, _blueprint(relationship)
    )

    exit_code = main(
        [
            str(left_path),
            str(right_path),
            "--model",
            str(model_path),
            "--relation",
            "orders_customers_legacy",
            "--measure",
            "left:amount",
        ]
    )

    captured = capsys.readouterr()
    assert exit_code == 0, captured.err
    assert json.loads(captured.out)["joined"] == {"row_count": 4, "sum": 280}


def test_legacy_key_mode_and_right_side_measure_work(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    left_path, right_path, _ = _write_inputs(tmp_path)
    left_path.write_text(
        "order_id,customer_id,amount\n1,C1,10\n2,C1,20\n3,C2,50\n",
        encoding="utf-8",
    )

    exit_code = main(
        [
            str(left_path),
            str(right_path),
            "--key",
            "customer_id=customer_id",
            "--measure",
            "right:score",
        ]
    )

    captured = capsys.readouterr()
    assert exit_code == 0, captured.err
    report = json.loads(captured.out)
    assert report["measure"] == {"side": "right", "column": "score"}
    assert report["right"] == {"row_count": 4, "sum": 23}
    assert report["joined"] == {"row_count": 5, "sum": 33}
    assert "右表 customers.score" in report["scope"]
    assert "其中 1 行未进入关联结果" in report["summary"][1]
    assert "相关指标变化为 -5" in report["summary"][1]
    assert "关联前右表 customers.score 指标合计为 23，关联后为 33。" in report["summary"][2]


def test_help_describes_measure_side_and_column_format(
    capsys: pytest.CaptureFixture[str],
):
    with pytest.raises(SystemExit) as exc_info:
        main(["--help"])

    captured = capsys.readouterr()
    assert exc_info.value.code == 0
    assert "left:字段名|right:字段名" in captured.out
    assert "left|right:字段名" not in captured.out


@pytest.mark.parametrize(
    "options",
    [
        ["--model", "{model}"],
        ["--relation", "orders_customers"],
        ["--model", "{model}", "--relation", "missing"],
        [
            "--model",
            "{model}",
            "--relation",
            "orders_customers",
            "--key",
            "customer_id=customer_id",
        ],
        [
            "--model",
            "{model}",
            "--relation",
            "orders_customers",
            "--measure",
            "right:score",
        ],
    ],
)
def test_model_mode_restrictions_return_cli_errors(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    options: list[str],
):
    left_path, right_path, model_path = _write_inputs(tmp_path)
    command = [str(left_path), str(right_path), "--measure", "left:amount"]
    command.extend(value.format(model=str(model_path)) for value in options)

    exit_code = main(command)

    captured = capsys.readouterr()
    assert exit_code == 2
    assert "错误：" in captured.err


@pytest.mark.parametrize(
    "relationship",
    [
        {
            "name": "orders_customers",
            "source_table": "orders",
            "source_columns": ["order_id", "customer_id"],
            "target_table": "customers",
            "target_columns": ["customer_id", "customer_id"],
        },
        {
            "name": "orders_customers",
            "source_table": "orders",
            "source_columns": ["unknown"],
            "target_table": "customers",
            "target_columns": ["customer_id"],
        },
    ],
)
def test_invalid_or_unsupported_model_relationships_return_cli_error(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    relationship: dict,
):
    left_path, right_path, model_path = _write_inputs(
        tmp_path, _blueprint(relationship)
    )

    exit_code = main(
        [
            str(left_path),
            str(right_path),
            "--model",
            str(model_path),
            "--relation",
            "orders_customers",
            "--measure",
            "left:amount",
        ]
    )

    captured = capsys.readouterr()
    assert exit_code == 2
    assert "错误：" in captured.err


@pytest.mark.parametrize("collision", ["csv", "model", "outputs"])
def test_output_path_collisions_are_rejected_without_overwriting(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    collision: str,
):
    left_path, right_path, model_path = _write_inputs(tmp_path)
    command = [
        str(left_path),
        str(right_path),
        "--model",
        str(model_path),
        "--relation",
        "orders_customers",
        "--measure",
        "left:amount",
    ]
    if collision == "csv":
        command.extend(["--report-out", str(left_path)])
        original = ORDERS
        protected_path = left_path
    elif collision == "model":
        command.extend(["--sql-out", str(model_path)])
        original = model_path.read_text(encoding="utf-8")
        protected_path = model_path
    else:
        shared_output = tmp_path / "same-output.json"
        command.extend(["--report-out", str(shared_output), "--sql-out", str(shared_output)])
        original = None
        protected_path = shared_output

    exit_code = main(command)

    captured = capsys.readouterr()
    assert exit_code == 2
    assert "不同路径" in captured.err
    if original is None:
        assert not protected_path.exists()
    else:
        assert protected_path.read_text(encoding="utf-8") == original
