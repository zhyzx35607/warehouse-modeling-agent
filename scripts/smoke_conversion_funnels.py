"""构建看板并通过本地 HTTP 服务检查转化漏斗上传、分析和导出。"""
from __future__ import annotations

import csv
import io
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def build_dashboard() -> None:
    dashboard = ROOT / "dashboard"
    output = dashboard / "dist" / "index.html"
    sources = [
        dashboard / "index.html",
        dashboard / "vite.config.js",
        dashboard / "package.json",
        dashboard / "package-lock.json",
    ]
    sources.extend(path for path in (dashboard / "src").rglob("*") if path.is_file())
    if output.exists() and all(path.stat().st_mtime_ns <= output.stat().st_mtime_ns for path in sources):
        return
    npm = shutil.which("npm")
    if not npm:
        raise RuntimeError("构建看板需要 Node.js 和 npm")
    if not (dashboard / "node_modules" / ".bin" / "vite").exists():
        subprocess.run([npm, "ci", "--ignore-scripts"], cwd=dashboard, check=True)
    build_environment = os.environ.copy()
    build_environment["NODE_OPTIONS"] = "--max-old-space-size=2048"
    subprocess.run([npm, "run", "build"], cwd=dashboard, env=build_environment, check=True)


def main() -> None:
    build_dashboard()
    sample_path = ROOT / "examples" / "conversion_funnels" / "events.csv"
    csv_text = sample_path.read_text(encoding="utf-8")
    app = subprocess.Popen(
        [sys.executable, "-m", "warehouse_demo", "--serve", "--host", "127.0.0.1", "--port", "0"],
        cwd=ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )
    ready_line = app.stdout.readline() if app.stdout else ""
    match = re.search(r":(\d+)(?:/|$)", ready_line)
    if not match:
        app.terminate()
        raise RuntimeError(f"看板服务未能启动：{ready_line.strip()}")
    base = f"http://127.0.0.1:{match.group(1)}"

    def call(path: str, payload: dict | None = None, binary: bool = False):
        request = Request(
            base + path,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None,
            headers={"Content-Type": "application/json; charset=utf-8"},
        )
        with urlopen(request, timeout=15) as response:
            body = response.read()
            return (body, response.headers) if binary else json.loads(body)

    def analyze(window_hours: int, steps: list[str], dimension_column: str = "") -> dict:
        return call("/api/demo/conversion-funnels/analyze", {
            "csv_text": csv_text,
            "user_column": "user_id",
            "event_column": "event_name",
            "timestamp_column": "event_time",
            "steps": steps,
            "window_hours": window_hours,
            "dimension_column": dimension_column,
        })

    def options(window_hours: int, steps: list[str], dimension_column: str = "") -> dict:
        return {
            "csv_text": csv_text,
            "user_column": "user_id",
            "event_column": "event_name",
            "timestamp_column": "event_time",
            "steps": steps,
            "window_hours": window_hours,
            "dimension_column": dimension_column,
        }

    def counts(result: dict) -> list[int]:
        return [step["reached_users"] for step in result["steps"]]

    try:
        page, _ = call("/conversion-funnels", binary=True)
        assert b'<div id="app">' in page
        assets = sorted((ROOT / "dashboard" / "dist" / "assets").glob("*.js"))
        assert assets, "构建后的看板没有 JavaScript 入口资源"
        bundle = "\n".join(call(f"/assets/{asset.name}", binary=True)[0].decode("utf-8") for asset in assets)
        for marker in (
            "转化漏斗", "重复事件", "转化窗口", "人数", "流失",
            "/api/demo/conversion-funnels/preview",
            "/api/demo/conversion-funnels/analyze",
            "/api/demo/conversion-funnels/export/",
            "/api/demo/conversion-funnels/export/sql",
            "缺少必要字段",
        ):
            assert marker in bundle, f"看板资源缺少标记 {marker!r}"

        preview = call("/api/demo/conversion-funnels/preview", {
            "csv_text": csv_text, "event_column": "event_name",
        })
        assert preview["columns"] == ["user_id", "event_name", "event_time", "channel"]
        assert preview["row_count"] == 25
        assert preview["preview"][0]["event_name"] == "访问"
        assert set(preview["event_values"]) == {"访问", "注册", "付费", "分享", "收藏"}

        default_steps = ["访问", "注册", "付费"]
        baseline = analyze(24, default_steps)
        assert counts(baseline) == [6, 4, 2]
        assert baseline["steps"][0]["step_conversion_rate"] == 1.0
        assert baseline["steps"][1]["step_conversion_rate"] == 4 / 6
        assert baseline["steps"][1]["overall_conversion_rate"] == 4 / 6
        assert baseline["steps"][1]["dropoff_users"] == 2
        assert baseline["steps"][2]["step_conversion_rate"] == 0.5
        assert baseline["steps"][2]["overall_conversion_rate"] == 2 / 6
        assert baseline["steps"][2]["dropoff_users"] == 2
        assert baseline["missing_required_row_count"] == 1
        assert baseline["missing_field_counts"]["event_name"] == 1

        user_details = baseline["user_step_details"]
        for step, reached, dropped in ((1, 6, 0), (2, 4, 2), (3, 2, 2)):
            rows = [row for row in user_details if row["step"] == step]
            assert sum(row["status"] == "到达" for row in rows) == reached
            assert sum(row["status"] == "流失" for row in rows) == dropped
        step_two_losses = {
            row["user_id"] for row in user_details
            if row["step"] == 2 and row["status"] == "流失"
        }
        step_three_losses = {
            row["user_id"] for row in user_details
            if row["step"] == 3 and row["status"] == "流失"
        }
        assert step_two_losses == {"用户五", "用户六"}
        assert step_three_losses == {"用户二", "用户三"}

        assert counts(analyze(24, ["访问", "注册"])) == [6, 4]
        assert counts(analyze(24, ["访问", "注册", "付费", "分享", "收藏"])) == [6, 4, 2, 1, 1]
        try:
            analyze(24, ["访问", "注册", "付费", "分享", "收藏", "下单"])
        except HTTPError as error:
            assert error.code == 400
        else:
            raise AssertionError("六步漏斗应被拒绝")

        wider_window = analyze(72, default_steps)
        assert counts(wider_window) == [6, 4, 3]

        reordered = analyze(24, ["注册", "访问", "付费"])
        assert counts(reordered) == [5, 1, 1]

        grouped = analyze(24, default_steps, "channel")
        groups = {
            group["dimension"]: [step["reached_users"] for step in group["steps"]]
            for group in grouped["groups"]
        }
        assert groups == {
            "广告": [2, 2, 1],
            "推荐": [2, 0, 0],
            "自然流量": [2, 2, 1],
        }

        exported, headers = call(
            "/api/demo/conversion-funnels/export/csv",
            {
                "csv_text": csv_text,
                "user_column": "user_id",
                "event_column": "event_name",
                "timestamp_column": "event_time",
                "steps": default_steps,
                "window_hours": 24,
                "dimension_column": "channel",
            },
            binary=True,
        )
        assert "text/csv" in headers.get("Content-Type", "")
        exported_rows = list(csv.DictReader(io.StringIO(exported.decode("utf-8-sig"))))
        assert exported_rows and exported_rows[0]["分组"] == "全部"
        assert [int(row["到达人数"]) for row in exported_rows[:3]] == counts(grouped)

        expected = {"全部": grouped["steps"]}
        expected.update({group["dimension"]: group["steps"] for group in grouped["groups"]})
        for row in exported_rows:
            step = expected[row["分组"]][int(row["步骤序号"]) - 1]
            assert row["事件名"] == step["event"]
            assert int(row["到达人数"]) == step["reached_users"]
            assert int(row["流失人数"]) == step["dropoff_users"]
            for column, key in (
                ("上步转化率（%）", "step_conversion_rate"),
                ("首步转化率（%）", "overall_conversion_rate"),
            ):
                rate = step[key]
                if rate is None:
                    assert row[column] == ""
                else:
                    assert float(row[column]) == round(rate * 100, 2)
        assert len(exported_rows) == 12

        details_csv, details_headers = call(
            "/api/demo/conversion-funnels/export/users.csv",
            options(24, default_steps),
            binary=True,
        )
        assert "text/csv" in details_headers.get("Content-Type", "")
        details_rows = list(csv.DictReader(io.StringIO(details_csv.decode("utf-8-sig"))))
        assert len(details_rows) == len(user_details)
        expected_detail_rows = [
            (
                detail["user_id"], detail["dimension"] or "", str(detail["step"]),
                detail["event"], detail["status"], detail["event_time"],
            )
            for detail in user_details
        ]
        actual_detail_rows = [
            (
                row["用户标识"], row["分组"], row["步骤序号"], row["事件名"],
                row["状态"], row["事件时间"],
            )
            for row in details_rows
        ]
        assert actual_detail_rows == expected_detail_rows

        sql_bytes, sql_headers = call(
            "/api/demo/conversion-funnels/export/sql",
            options(24, default_steps, "channel"),
            binary=True,
        )
        assert "text/plain" in sql_headers.get("Content-Type", "")
        sql_text = sql_bytes.decode("utf-8")
        with sqlite3.connect(":memory:") as connection:
            cursor = connection.execute(sql_text)
            column_names = [column[0] for column in cursor.description]
            sql_rows = [dict(zip(column_names, row)) for row in cursor.fetchall()]
        expected_sql_groups = {"全部": grouped["steps"]}
        expected_sql_groups.update({group["dimension"]: group["steps"] for group in grouped["groups"]})
        csv_rows_by_key = {
            (row["分组"], int(row["步骤序号"])): row
            for row in exported_rows
        }
        assert len(sql_rows) == len(exported_rows)
        for sql_row in sql_rows:
            group_name = sql_row["group_name"]
            api_row = expected_sql_groups[group_name][sql_row["step"] - 1]
            csv_row = csv_rows_by_key[(group_name, sql_row["step"])]
            assert sql_row["step"] == api_row["step"]
            assert sql_row["event"] == api_row["event"]
            assert sql_row["reached_users"] == api_row["reached_users"]
            assert sql_row["dropoff_users"] == api_row["dropoff_users"]
            for rate_key in ("step_conversion_rate", "overall_conversion_rate"):
                if api_row[rate_key] is None:
                    assert sql_row[rate_key] is None
                else:
                    assert abs(sql_row[rate_key] - api_row[rate_key]) < 1e-9
            assert sql_row["event"] == csv_row["事件名"]
            assert sql_row["reached_users"] == int(csv_row["到达人数"])
            assert sql_row["dropoff_users"] == int(csv_row["流失人数"])
            for sql_key, csv_key in (
                ("step_conversion_rate", "上步转化率（%）"),
                ("overall_conversion_rate", "首步转化率（%）"),
            ):
                if sql_row[sql_key] is None:
                    assert csv_row[csv_key] == ""
                else:
                    assert round(sql_row[sql_key] * 100, 2) == float(csv_row[csv_key])
    finally:
        app.terminate()
        try:
            app.wait(timeout=5)
        except subprocess.TimeoutExpired:
            app.kill()
            app.wait(timeout=5)

    print("通过：CSV 预览、二至五步配置、缺失字段统计、用户到达/流失明细、重复事件去重、顺序与时限、渠道分组、明细 CSV 和 SQL 执行结果")


if __name__ == "__main__":
    main()
