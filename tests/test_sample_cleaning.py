import csv
from io import StringIO

import pytest

from warehouse_modeling_agent.sample_cleaning import analyze_csv, clean_csv
from warehouse_modeling_agent.join_workbench.core import _read_csv as read_imported_csv


def test_quality_preview_and_selected_cleanup_rules():
    source = (
        "id,amount,region\n"
        "1, 10 ,north\n"
        "2,not-a-number,\n"
        "1, 10 ,north\n"
        "3,12,east\n"
    )

    report = analyze_csv(source, "orders.csv")
    assert report["source"] == "orders.csv"
    assert report["missing_cells"] == 1
    assert report["duplicate_count"] == 1
    assert {issue["type"] for issue in report["format_issues"]} == {
        "surrounding_whitespace",
        "mixed_value_formats",
    }

    # The unselected whitespace and incomplete-row rules leave those values alone.
    result = clean_csv(source, ["remove_duplicate_rows"])
    assert result["removed_duplicate_rows"] == 1
    assert result["removed_incomplete_rows"] == 0
    assert result["rows"][0]["amount"] == " 10 "
    assert result["row_count"] == 3

    cleaned = clean_csv(source, [
        "trim_whitespace",
        "remove_incomplete_rows",
        "remove_duplicate_rows",
    ])
    assert cleaned["row_count"] == 2
    assert cleaned["removed_incomplete_rows"] == 1
    assert cleaned["removed_duplicate_rows"] == 1
    assert cleaned["rows"][0] == {"id": "1", "amount": "10", "region": "north"}
    parsed = list(csv.DictReader(StringIO(cleaned["csv"])))
    assert parsed == cleaned["rows"]
    assert source.startswith("id,amount,region\n1, 10 ,north")


def test_missing_marker_normalization_keeps_records_and_other_values():
    source = "id,value\n1, NULL \n2,   \n3,0\n4,\n"
    result = clean_csv(source, ["normalize_missing_values"])
    assert result["row_count"] == 4
    assert result["normalized_missing_cells"] == 2
    assert [row["value"] for row in result["rows"]] == ["", "", "0", ""]
    assert result["quality"]["rows"] == result["row_count"]
    assert result["quality"]["missing_cells"] == 3
    assert analyze_csv(result["csv"])["missing_cells"] == 3


def test_single_column_normalization_quality_keeps_empty_record():
    result = clean_csv("value\nNULL\n", ["normalize_missing_values"])

    assert result["rows"] == [{"value": ""}]
    assert result["quality"]["rows"] == result["row_count"] == 1
    assert result["quality"]["missing_cells"] == 1
    assert analyze_csv(result["csv"])["rows"] == 1
    assert len(read_imported_csv(result["csv"], "cleaned sample")[1]) == 1


def test_import_compatible_headers_and_blank_records():
    source = "Foo,foo\nA,B\n\n ,  \nC,D\n"
    columns, records = read_imported_csv(source, "sample")
    report = analyze_csv(source)
    cleaned = clean_csv(source)

    assert columns == report["columns"] == cleaned["columns"] == ["Foo", "foo"]
    assert len(records) == report["rows"] == cleaned["row_count"] == 2
    assert report["missing_cells"] == 0
    with pytest.raises(ValueError, match="列名必须唯一"):
        analyze_csv("Foo,Foo\nA,B\n")


def test_clean_rules_must_be_a_list_or_tuple_of_strings():
    source = "id,value\n1,x\n"
    for malformed_rules in ("trim_whitespace", None, [None], [["trim_whitespace"]]):
        with pytest.raises(ValueError, match="字符串列表"):
            clean_csv(source, malformed_rules)
