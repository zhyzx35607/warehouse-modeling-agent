import csv
from io import StringIO

import pytest

from warehouse_modeling_agent.value_mapping import (
    apply_value_mapping,
    common_column_values,
    preview_value_mapping,
)


def test_preview_maps_multiple_values_and_download_result_round_trips():
    source = "地区,订单号\n北京,1\n北京市,2\nBeijing,3\n上海,4\n北京,5\n"
    mapping = {"北京": "北京", "北京市": "北京", "Beijing": "北京"}

    assert common_column_values(source, "地区", limit=3) == [
        {"value": "北京", "count": 2},
        {"value": "北京市", "count": 1},
        {"value": "Beijing", "count": 1},
    ]

    preview = preview_value_mapping(source, "地区", mapping, preview_limit=1)
    assert preview["affected_rows"] == 2
    assert preview["preview"] == [{
        "row_number": 2,
        "old_value": "北京市",
        "new_value": "北京",
        "before": {"地区": "北京市", "订单号": "2"},
        "after": {"地区": "北京", "订单号": "2"},
    }]
    assert preview["row_count"] == 5

    result = apply_value_mapping(source, "地区", mapping)
    downloaded = list(csv.DictReader(StringIO(result["csv"])))
    assert [row["地区"] for row in downloaded] == ["北京", "北京", "北京", "上海", "北京"]
    assert result["affected_rows"] == 2
    assert source.splitlines()[1] == "北京,1"


def test_mapping_preserves_empty_values_and_validates_column_and_input():
    source = "地区,数量\n,1\n未知,2\n"
    result = apply_value_mapping(source, "地区", {"": "未填写", "未知": "北京"})
    assert [row["地区"] for row in result["rows"]] == ["未填写", "北京"]
    assert result["affected_rows"] == 2
    with pytest.raises(ValueError, match="没有字段"):
        common_column_values(source, "不存在")
    with pytest.raises(ValueError, match="字符串到字符串"):
        preview_value_mapping(source, "地区", {"未知": None})
