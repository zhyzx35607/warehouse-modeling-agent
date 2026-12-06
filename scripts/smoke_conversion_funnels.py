"""构建看板并通过本地 HTTP 服务检查转化漏斗上传、分析和导出。"""
from __future__ import annotations

import csv
import io
import json
import os
import shutil
import subprocess
import sys
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path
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
    from warehouse_demo import server as module

    sample_path = ROOT / "examples" / "conversion_funnels" / "events.csv"
    csv_text = sample_path.read_text(encoding="utf-8")
    server = ThreadingHTTPServer(("127.0.0.1", 0), module.Handler)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    base = f"http://127.0.0.1:{server.server_port}"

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
            "/api/demo/conversion-funnels/export/csv",
        ):
            assert marker in bundle, f"看板资源缺少标记 {marker!r}"

        preview = call("/api/demo/conversion-funnels/preview", {
            "csv_text": csv_text, "event_column": "event_name",
        })
        assert preview["columns"] == ["user_id", "event_name", "event_time", "channel"]
        assert preview["row_count"] == 20
        assert preview["preview"][0]["event_name"] == "访问"
        assert set(preview["event_values"]) == {"访问", "注册", "付费"}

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
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=5)

    print("通过：CSV 预览、三步漏斗、重复事件去重、窗口与步骤顺序变化、渠道分组，以及分析结果与 CSV 导出逐项一致")


if __name__ == "__main__":
    main()
