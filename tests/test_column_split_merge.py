import csv
import io
import json
from http.server import ThreadingHTTPServer
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from warehouse_demo import server
from warehouse_modeling_agent.column_split_merge import preview_merge, preview_split


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setattr(server.studio, "data_directory", lambda _root: tmp_path)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    thread = Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{httpd.server_port}"
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=2)


def _request(api, path, payload=None):
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    request = Request(
        api + path,
        data=body,
        headers={"Content-Type": "application/json"},
    )
    try:
        response = urlopen(request, timeout=3)
    except HTTPError as error:
        response = error
    with response:
        return response.status, response.read(), response.headers


def test_split_preview_apply_dataset_and_csv_routes(api):
    uploaded_status, uploaded_body, _ = _request(api, "/api/demo/join/datasets", {
        "name": "specs.csv",
        "csv_text": "规格,编号\n棉麻,M1\n羊毛,L2\n\"灯芯绒,细条,藏青,修身\",M3\n",
    })
    assert uploaded_status == 200
    dataset_id = json.loads(uploaded_body)["dataset"]["id"]
    route = f"/api/demo/join/datasets/{dataset_id}/column-split-merge"
    payload = {
        "operation": "split",
        "column": "规格",
        "delimiter": ",",
        "max_columns": 3,
        "new_columns": ["材质", "尺码", "其他规格"],
    }

    preview_status, preview_body, _ = _request(api, route + "/preview", payload)
    preview = json.loads(preview_body)
    assert preview_status == 200
    assert preview["columns"] == ["规格", "材质", "尺码", "其他规格", "编号"]
    assert preview["short_row_count"] == 2
    assert preview["overflow_row_count"] == 1
    assert preview["preview"][-1]["after"] == {
        "规格": "灯芯绒,细条,藏青,修身",
        "材质": "灯芯绒",
        "尺码": "细条",
        "其他规格": "藏青,修身",
        "编号": "M3",
    }

    for names in (["材质", "尺码"], ["材质", "尺码", "其他规格", "备注"]):
        invalid = {**payload, "new_columns": names}
        status, body, _ = _request(api, route + "/preview", invalid)
        assert status == 400
        assert json.loads(body)["detail"] == "新字段名称数量必须与拆分列数一致"

    applied_status, applied_body, _ = _request(api, route + "/apply", payload)
    applied = json.loads(applied_body)
    assert applied_status == 200
    assert applied["dataset"]["columns"] == preview["columns"]
    assert applied["preview"] == preview["preview"]

    current_status, current_body, _ = _request(api, f"/api/demo/join/datasets/{dataset_id}")
    current = json.loads(current_body)
    assert current_status == 200
    assert current["dataset"]["row_count"] == 3
    current_rows = list(csv.DictReader(io.StringIO(current["csv_text"])))
    assert current_rows[0]["材质"] == "棉麻"
    assert current_rows[0]["尺码"] == ""
    assert current_rows[1]["其他规格"] == ""
    assert current_rows[2]["其他规格"] == "藏青,修身"

    download_status, downloaded, headers = _request(api, f"/api/demo/join/datasets/{dataset_id}/csv")
    assert download_status == 200
    assert headers.get("Content-Type", "").startswith("text/csv")
    downloaded_rows = list(csv.DictReader(io.StringIO(downloaded.decode("utf-8-sig"))))
    assert downloaded_rows == current_rows


def test_split_preview_pads_short_rows_and_folds_overflow():
    result = preview_split(
        '规格,编号\n"棉麻，宽松",M1\n羊毛,M2\n"灯芯绒，细条，藏青，修身",M3\n,M4\n',
        "规格",
        "，",
        3,
        ["材质", "版型", "其他规格"],
    )
    assert result["rows"] == [
        {"规格": "棉麻，宽松", "材质": "棉麻", "版型": "宽松", "其他规格": "", "编号": "M1"},
        {"规格": "羊毛", "材质": "羊毛", "版型": "", "其他规格": "", "编号": "M2"},
        {"规格": "灯芯绒，细条，藏青，修身", "材质": "灯芯绒", "版型": "细条", "其他规格": "藏青，修身", "编号": "M3"},
        {"规格": "", "材质": "", "版型": "", "其他规格": "", "编号": "M4"},
    ]
    assert result["short_row_count"] == 3
    assert result["overflow_row_count"] == 1
    assert result["columns"] == ["规格", "材质", "版型", "其他规格", "编号"]
    assert result["preview"][0]["before"]["规格"] == "棉麻，宽松"


def test_merge_respects_field_order_and_skips_empty_values():
    source = "姓,名,城市\n林,小雨,上海\n,明,北京\n"
    skipped = preview_merge(source, ["名", "姓"], " ", "姓名", True)
    kept = preview_merge(source, ["姓", "名"], " ", "姓名", False)

    assert [row["姓名"] for row in skipped["rows"]] == ["小雨 林", "明"]
    assert [row["姓名"] for row in kept["rows"]] == ["林 小雨", " 明"]
    assert skipped["columns"] == ["姓", "名", "姓名", "城市"]
    assert skipped["preview"][0]["before"] == {"姓": "林", "名": "小雨", "城市": "上海"}
