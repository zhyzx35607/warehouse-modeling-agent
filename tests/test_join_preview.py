import sqlite3

from warehouse_modeling_agent.join_preview import export_csv, export_sql, preview_csv


def test_composite_left_preview_export_and_sql_match():
    orders = "order_id,customer_id,region,amount\n1,c1,north,12\n2,c2,south,8\n3,c1,north,5\n"
    customers = "customer_id,region,name\nc1,north,Ada\nc1,north,Lin\nc2,east,Bo\n"
    result = preview_csv(
        orders,
        customers,
        left_name="orders.csv",
        right_name="customers.csv",
        key_pairs=[{"left": "customer_id", "right": "customer_id"}, {"left": "region", "right": "region"}],
        join_type="left",
        output_columns=[
            {"side": "left", "column": "order_id"},
            {"side": "right", "column": "name"},
        ],
    )
    assert result["stats"]["matched_left_rows"] == 2
    assert result["stats"]["unmatched_left_rows"] == 1
    assert result["stats"]["output_row_count"] == 5
    assert [row["order_id"] for row in result["rows"]] == ["1", "1", "2", "3", "3"]
    assert result["rows"][2]["name"] is None
    assert len(export_csv(result).splitlines()) == 6

    db = sqlite3.connect(":memory:")
    db.executescript(
        'CREATE TABLE "orders" ("order_id" TEXT, "customer_id" TEXT, "region" TEXT, "amount" TEXT);'
        'CREATE TABLE "customers" ("customer_id" TEXT, "region" TEXT, "name" TEXT);'
        "INSERT INTO orders VALUES ('1','c1','north','12'), ('2','c2','south','8'), ('3','c1','north','5');"
        "INSERT INTO customers VALUES ('c1','north','Ada'), ('c1','north','Lin'), ('c2','east','Bo');"
    )
    query_rows = db.execute(export_sql(result)).fetchall()
    assert sorted(query_rows) == sorted(tuple(row[column] for column in result["columns"]) for row in result["rows"])


def test_same_name_output_headers_remain_distinct():
    result = preview_csv(
        "id,value\n1,left\n",
        "id,value\n1,right\n",
        key_pairs=[{"left": "id", "right": "id"}],
        output_columns=[{"side": "left", "column": "value"}, {"side": "right", "column": "value"}],
    )
    assert result["columns"] == ["value_left", "value_right"]
    assert result["rows"] == [{"value_left": "left", "value_right": "right"}]


def test_sql_output_aliases_are_case_insensitive_and_suffix_collisions_are_avoided():
    result = preview_csv(
        "id,value,value_right\n1,left,kept\n",
        "ID,value\n1,right\n",
        left_name="left.csv",
        right_name="right.csv",
        key_pairs=[{"left": "id", "right": "ID"}],
    )
    assert result["columns"] == [
        "id_left", "value_left", "value_right", "ID_right", "value_right_2"
    ]

    with sqlite3.connect(":memory:") as db:
        db.executescript(
            'CREATE TABLE "left" (id TEXT, value TEXT, value_right TEXT);'
            'CREATE TABLE "right" (ID TEXT, value TEXT);'
            'INSERT INTO "left" VALUES ("1", "left", "kept");'
            'INSERT INTO "right" VALUES ("1", "right");'
        )
        assert db.execute(export_sql(result)).fetchall() == [
            tuple(row[column] for column in result["columns"])
            for row in result["rows"]
        ]


def test_sql_preserves_source_headers_with_surrounding_spaces():
    result = preview_csv(
        '" customer_id ",amount\nc1,12\n',
        '" customer_id ",name\nc1,Ada\n',
        left_name="orders.csv",
        right_name="customers.csv",
        key_pairs=[{"left": " customer_id ", "right": " customer_id "}],
    )
    with sqlite3.connect(":memory:") as db:
        db.executescript(
            'CREATE TABLE "orders" (" customer_id " TEXT, amount TEXT);'
            'CREATE TABLE "customers" (" customer_id " TEXT, name TEXT);'
            'INSERT INTO "orders" VALUES ("c1", "12");'
            'INSERT INTO "customers" VALUES ("c1", "Ada");'
        )
        assert db.execute(export_sql(result)).fetchall() == [
            tuple(row[column] for column in result["columns"])
            for row in result["rows"]
        ]


def test_sql_matches_trimmed_and_missing_keys_and_preview_limit():
    result = preview_csv(
        'id,value\n"\t1\u3000",匹配\n"\u3000",空键\n',
        'id,value\n1,客户\n"\t",空键客户\n',
        left_name="订单.csv",
        right_name="客户.csv",
        key_pairs=[{"left": "id", "right": "id"}],
        join_type="left",
        preview_limit=1,
    )
    assert len(result["preview_rows"]) == 1
    assert len(result["rows"]) == 2
    assert result["stats"]["matched_left_rows"] == 1
    with sqlite3.connect(":memory:") as db:
        db.executescript('CREATE TABLE "订单" (id TEXT, value TEXT); CREATE TABLE "客户" (id TEXT, value TEXT);')
        db.executemany('INSERT INTO "订单" VALUES (?, ?)', [("\t1\u3000", "匹配"), ("\u3000", "空键")])
        db.executemany('INSERT INTO "客户" VALUES (?, ?)', [("1", "客户"), ("\t", "空键客户")])
        assert db.execute(export_sql(result)).fetchall() == [tuple(row.values()) for row in result["rows"]]
