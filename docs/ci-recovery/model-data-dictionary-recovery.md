# Studio 模型数据字典：CI 恢复记录

状态截至 **2026-12-18**。本文分别记录原始 GitHub Actions 页面可见信息、本地历史断言重放，以及当前恢复代码的本地验证；本地通过不等于远程 CI 已转绿。这里的模型数据字典读取已保存模型版本，不是 `/data-dictionary` 中基于导入 CSV、可编辑持久化的字段说明书。

## 原始失败证据与边界

- [原始失败任务](https://github.com/zhyzx35607/warehouse-modeling-agent/actions/runs/50328190890/job/155248542560)：运行标识 `50328190890`，任务标识 `155248542560`，任务为 `dashboard`，关联提交为 `daa3c0358a1c935485f034dcbc7786cb0ca38403`，日期为 2026-12-18。
- 原始页面及注解确认失败步骤为 `Run python scripts/smoke_model_data_dictionary.py`，退出码为 `1`。逐行日志需要登录后查看，因此目前没有取得该次运行的首个原始异常及完整调用栈。
- 以下四列与三列不匹配的异常来自**本地历史脚本重放**，不能写成从该 GitHub 运行日志提取的错误，也不能仅凭原始页面的退出码断定远程失败只有这一个原因。

## 本地历史重放与修复依据

历史脚本从字段表每行读取全部 `th, td` 文本，再与只有“字段名、类型、说明”的三列期望值进行整体比较。当前页面在这些信息之后增加了“血缘”列。本地重放旧断言时，真实浏览器得到：

```text
AssertionError [ERR_ASSERTION]: Expected values to be strictly deep-equal:
实际：
[
  ['order_id', 'integer', '订单唯一标识', '查看血缘'],
  ['amount', 'decimal', '暂无字段说明（请补充）', '查看血缘']
]
期望：
[
  ['order_id', 'integer', '订单唯一标识'],
  ['amount', 'decimal', '暂无字段说明（请补充）']
]
```

重放命令记录为 `python scripts/.smoke_model_data_dictionary_historical_replay.py`，退出码为 `1`；该临时历史脚本不作为当前可执行入口提交。原始命令、状态和完整异常分别保存在本机 `$TMPDIR/model-data-dictionary-history-replay/` 下的 `command.txt`、`status.txt`、`stderr.log`，不是 GitHub 原始运行产物。

这证明了历史冒烟与当前表格结构之间的兼容性问题，不证明字段内容或页面本身损坏。恢复保留第四列功能：先要求每行恰好四列，再单独验证血缘按钮唯一、可用且具有对应字段的中文无障碍名称；只有前三列参与字段名、类型和说明的逐字段比较。该数据字典冒烟验证的是血缘**入口**，不点击入口，也不声称验证点击后的血缘详情。

当前仓库中可审阅的恢复提交为 `799be0ecb85b5553f25901140aa622c7a2e0a8d8` 和 `f35b37d71c89c1cb6b7a132753d3094392f54db7`。前者扩充模型数据字典冒烟的中文帮助、持久证据及工作流产物上传；后者进一步核对版本与模型选中上下文、第四列血缘入口和清理结果，并补充定向单元测试。它们是本地代码历史，不是远程已通过运行的证明。

## 依赖与 Chromium 缓存复用

工作流使用 Python 3.12、Node.js 22。已留存的本地环境检查记录为 Python `3.12.3`、Node.js `v22.23.1`、npm `10.9.8`。依赖安装与生产构建从仓库根目录执行：

```bash
export TMPDIR="${TMPDIR:-/tmp}"
mkdir -p "$TMPDIR"
export PIP_CACHE_DIR="$TMPDIR/warehouse-pip-cache"
export npm_config_cache="$TMPDIR/warehouse-npm-cache"
export PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1
python -m pip install -e '.[dev]'
npm --prefix dashboard ci --ignore-scripts --include=optional
NODE_OPTIONS=--max-old-space-size=2048 npm --prefix dashboard run build
```

以上命令假定已激活 Python 3.12 虚拟环境。本轮恢复**不执行任何浏览器下载**；保留已有 `PLAYWRIGHT_BROWSERS_PATH`，或复用 Playwright 默认缓存。先检查现有可执行文件：

```bash
browser_executable="$(cd dashboard && node -e 'console.log(require("playwright").chromium.executablePath())')"
test -x "$browser_executable" || {
  printf '找不到现有 Playwright Chromium：%s\n' "$browser_executable" >&2
  exit 1
}
printf '复用 Playwright Chromium：%s\n' "$browser_executable"
```

检查失败时应指向已安装的缓存，不运行 `npx playwright install`。共享库缺失也应保留原始启动错误，不能把浏览器或系统依赖安装写成已执行的恢复步骤。[README 的模型详情说明](../../README.md#预览与导出模型依赖-mermaid-图)将首次安装用户的可选下载命令与此缓存复用流程分开。

## 已核实的本地构建与串行冒烟

以下结果读取自本机 `$TMPDIR/workflow-round2/dashboard/events.jsonl` 及相应步骤日志。日志包含本地工作目录和执行时间，是**本地工作流复验**，不是原始 GitHub Actions 日志。时间均为 **2026-12-18 UTC**。

| 检查 | 开始时间 | 完成时间 | 结果与日志 |
| --- | --- | --- | --- |
| `npm run build` | 18:52:56 | 18:54:03 | 退出 `0`；`dashboard/09.txt`，有非失败的大分块提示 |
| `node --test tests/*.test.mjs` | 18:54:20 | 18:54:22 | 退出 `0`，`71` 项通过；`dashboard/14.txt` |
| `python scripts/smoke_model_lineage.py` | 18:58:42 | 18:58:59 | 退出 `0`；`dashboard/29.txt` |
| `python scripts/smoke_model_lineage_export.py` | 18:58:59 | 18:59:25 | 退出 `0`；`dashboard/30.txt` |
| `python scripts/smoke_model_dependency_map.py` | 18:59:25 | 18:59:37 | 退出 `0`；`dashboard/31.txt` |
| `python scripts/smoke_model_data_dictionary.py --artifacts-dir "${TMPDIR}/model-data-dictionary-artifacts"` | 18:59:37 | 18:59:42 | 退出 `0`；`dashboard/32.txt` |

四个模型冒烟的开始、完成时间确认它们按上述顺序串行执行，没有把并发结果当作串行复验。最后一步的 `studio-server.log` 记录 `/health`、`/studio`、数据探查、编译、所选版本及模型依赖等请求均返回 `200`；这是该冒烟自行启动的真实生产服务，不是仅检查开发服务器启动信息。

需要再次验证时，在同一虚拟环境及缓存配置中按顺序运行；不要添加 `&` 或并行测试参数：

```bash
set -euo pipefail
export TMPDIR="${TMPDIR:-/tmp}"
mkdir -p "$TMPDIR"
{
  date -u '+串行复验开始：%Y-%m-%dT%H:%M:%SZ'
  python scripts/smoke_model_lineage.py
  python scripts/smoke_model_lineage_export.py
  python scripts/smoke_model_dependency_map.py
  python scripts/smoke_model_data_dictionary.py --artifacts-dir "$TMPDIR/model-data-dictionary-artifacts"
  date -u '+串行复验完成：%Y-%m-%dT%H:%M:%SZ'
} 2>&1 | tee "$TMPDIR/model-data-dictionary-serial.log"
```

冒烟使用临时 `orders` CSV、独立的 `WAREHOUSE_STUDIO_DATA` 和动态端口，自行启动并停止服务，不读取或修改项目数据目录。它真实选择已保存版本和 `ods_orders`，核对两个字段以及恰好一处缺省说明，并下载、逐字比较完整 Markdown；页面异常、控制台错误及 HTTP `5xx` 都会使检查失败。

## 截图、字段摘要与清理证据

上表最后一次已核实运行的产物根目录是本机 `$TMPDIR/workflow-round2/tmp/model-data-dictionary-artifacts/`。这些是临时目录中的实跑证据，未把截图或运行数据加入仓库；离开该环境前需另行归档。

- `model-data-dictionary.png`：字段表截图；脚本用 Pillow 检查 PNG 可解码、尺寸至少 `100 × 100` 且像素不过于单一。
- `model-data-dictionary-selection.png`：版本与模型选中上下文截图；这两张截图不是占位文件。
- `model-data-dictionary-verification.json`：模型为 `ods_orders`，版本为 `6ad1b70884ec426ba1e4b178d0ffdd9d`；`expected_fields` 与 `actual_fields` 完全一致。
- `ods_orders-v6ad1b70884ec426ba1e4b178d0ffdd9d-字段说明书.md`：真实浏览器下载文件，文件名与正文均已核对。
- `browser.stdout.log`、`browser.stderr.log`、`studio-server.log`：浏览器操作及服务请求记录；该次浏览器标准错误日志为空。
- `cleanup.json`：`server_stopped=true`、`temporary_directory_removed=true`、`browser_returncode=0`；服务结束码为 `-15`，对应脚本清理时终止临时服务，并非浏览器失败。

摘要中的完整字段期望与实际结果为：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `order_id` | `integer` | 订单唯一标识 |
| `amount` | `decimal` | 暂无字段说明（请补充） |

## 结论与未确认事项

本地旧断言已复现四列与三列不一致；现有恢复代码的生产构建、四个串行真实浏览器冒烟及字段/下载证据均有上述成功日志支持。没有修改页面来删除血缘列，也没有用静态截图代替页面操作。

原始 GitHub 失败步骤的首个异常仍未取得；本记录不把本地重放冒充远程原始日志，不宣称远程最新工作流已恢复，也不把尚未执行的新验证写成通过。后续远程复验应另附新运行链接、提交 SHA、实际任务与步骤结果及相应产物，不能沿用本地成功记录代替。
