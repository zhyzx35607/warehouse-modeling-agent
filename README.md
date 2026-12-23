# 数仓建模 Agent

从源数据探查、分层建模到质量诊断的个人数仓建模 Agent 工作台。**本地数据实验室可直接导入 CSV，实际落表、对账、比较运行并导出产物，无需模型服务或外部数据库。**Live 工作流保留 LangGraph、结构化 SQL 编译器、人工确认和数据库/调度适配器，并可从模型 SQL 查看输出字段的上游来源。

每次成功编译还会保存模型版本快照，可在 Studio 比较表、字段、关系的结构变化和 SQL 文本差异，并下载 JSON 差异报告。也可不启动看板，直接用 [`warehouse-model-version-diff`](#warehouse-model-version-diff) 比较本地模型版本并估算表级下游影响；需要字段契约差异或 PostgreSQL 迁移草稿时，使用 [`warehouse-model-diff`](#warehouse-model-diff)；只比较 `models`/`fields` schema 快照时，使用 [`warehouse-model-schema-diff`](#warehouse-model-schema-diff)。

[![Verify](https://github.com/zhyzx35607/warehouse-modeling-agent/actions/workflows/verify.yml/badge.svg)](https://github.com/zhyzx35607/warehouse-modeling-agent/actions/workflows/verify.yml)

![v0.2 实际 CSV 导入、历史运行与六阶段执行轨迹](docs/screenshots/v02-lab.jpg)

## 功能亮点

- **本地 CSV 实验室**：导入自己的 UTF-8 CSV，在 SQLite 中完成探查、预览、质量检查、关联、指标汇总和结果下载。
- **Studio 模型 SQL 预览**：从当前蓝图或已保存版本选择模型与 SQL 方言，生成可复制或下载的脚本；不执行 SQL、不落表或创建版本。
- **Studio 模型查询结果预览**：选择已保存的编译版本和模型，查看查询字段、样例行及结果行数。
- **Studio 模型依赖图**展示当前蓝图和已保存版本中的上下游关系，点击模型节点可继续追踪。
- **Studio 字段级模型血缘**：点击字段追踪上游来源与下游影响，查看计算表达式、复制字段路径，并区分未解析来源。
- **受约束的分层建模**：从 ODS、DIM、DWD、DWS 到 ADS 生成可审阅的模型蓝图、SQL 和字段来源，保留人工确认入口。
- **模型字段字典 CSV**可把单个或多个模型的字段元数据交给分析和报表同事。[导出步骤](#导出模型字段字典与建表-sql)
- **模型目录 Markdown 字典**：通过 `warehouse-model-dictionary` 按文件名顺序读取目录中的 JSON 模型定义，一次生成一个或多个模型的字段说明。[目录用法](#按目录导出模型-markdown-字典)
- **独立字段级血缘 CLI**：读取本地模型蓝图，追踪指定字段的上游来源或下游影响，不必启动 Studio。[使用指南](#终端字段级模型血缘)
- **模型下游影响 CLI**：读取单个蓝图或模型目录，输出表级下游影响清单，并可导出详细 JSON 或 Markdown 报告。[使用指南](#终端查询模型下游影响)
- **模型上游运行清单 CLI**：读取模型目录，计算指定模型的最小上游闭包，并按依赖拓扑生成运行顺序及依赖原因；只读蓝图，不执行 SQL。[使用指南](#终端生成模型上游运行清单)
- **无下游模型候选扫描 CLI**：读取蓝图目录或单文件，找出没有下游模型消费的候选并导出中文清理清单；只报告候选，不删除或修改模型。[使用说明](#终端扫描无下游模型候选)
- **模型版本比较**：每次编译保存版本 ID、创建时间、表数和字段数，可比较表、字段、关系的新增、删除和修改，以及两个已保存版本的 SQL 文本差异；独立的 [`warehouse-model-version-diff`](#warehouse-model-version-diff) 可比较本地 JSON 并估算下游影响，`warehouse-model-diff` 可另行比较字段契约并生成迁移草稿，`warehouse-model-schema-diff` 可比较 `models`/`fields` schema 快照。
- **可复核的接口产物**：通过版本列表、版本详情和差异接口查看同一份快照，直接下载 JSON 报告供审阅或后续校验。
- **离线可重复验证**：示例 CSV、临时 SQLite 数据目录和 HTTP 冒烟脚本均在本机运行，不要求模型服务或外部数据库。

## 快速开始

本地数据实验室使用本机 SQLite 和默认配置。以下步骤会启动看板，并用两份临时 CSV 完成关联结果汇总。全新环境请先安装 Python 3.12（含 `venv`）、Node.js 22 和 npm，与 CI 使用的版本一致。项目支持 Python 3.11 及以上。请在可联网的 Linux 或 macOS 上进入仓库根目录，在 Bash 中执行以下命令。

若只需比较两份本地模型 JSON，可直接使用[模型版本差异 CLI](#模型版本差异)：只需安装 Python 项目，无需 Node.js、npm 或构建看板。

### 安装并启动

```bash
export TMPDIR="${TMPDIR:-/tmp}"
mkdir -p "$TMPDIR"
export UV_CACHE_DIR="$TMPDIR/warehouse-uv-cache"
export PIP_CACHE_DIR="$TMPDIR/warehouse-pip-cache"
export npm_config_cache="$TMPDIR/warehouse-npm-cache"
python3.12 --version
node --version
npm --version
python3.12 -m venv "$TMPDIR/warehouse-venv"
. "$TMPDIR/warehouse-venv/bin/activate"
python -m pip install -e '.[dev]'
npm --prefix dashboard ci --ignore-scripts --include=optional
NODE_OPTIONS=--max-old-space-size=2048 npm --prefix dashboard run build

mkdir -p "$TMPDIR/warehouse-metric-samples"
cat > "$TMPDIR/warehouse-metric-samples/orders.csv" <<'CSV'
订单号,地区,金额
1,华东,100
2,华东,50
3,华南,80
CSV
cat > "$TMPDIR/warehouse-metric-samples/customers.csv" <<'CSV'
订单号,客户
1,客户甲
2,客户乙
3,客户丙
CSV
```

虚拟环境和 pip、npm 缓存位于 `TMPDIR`。使用 uv 安装时会沿用 `UV_CACHE_DIR`。本地看板及模型关系导出的定向验证使用 `.[dev]`，与 CI 的看板任务一致。运行 Live 工作流或完整 Python 测试套件时，在已激活的虚拟环境中按 CI 的顺序安装仓库自带的调度器包和 `.[live,dev]`。

```bash
python -m pip install -e vendor/cli-anything-dolphinscheduler
python -m pip install -e '.[live,dev]'
```

安装和构建完成后，在当前终端启动看板。

```bash
python -m warehouse_demo --serve
```

服务默认监听 `127.0.0.1:8000`；完成下面步骤前，请保持该终端运行。重新打开终端时，需要激活同一虚拟环境；若自定义了 `TMPDIR`，也要使用相同目录。

### 完成首次关联汇总

1. 打开 <http://127.0.0.1:8000/join-datasets>，上传刚才生成的 `$TMPDIR/warehouse-metric-samples/orders.csv` 和 `customers.csv`。
2. 在“关联设置”中选择左表 `orders`、右表 `customers`，两侧关联字段都设为 `订单号`，关联方式选择“左连接”；左表和右表筛选方案均保持“不筛选”。
3. 在“关联设置”的“结果模式”中选择“指标汇总”，将分组字段设为 `地区`、求和字段设为 `金额`，然后点击“预览关联结果”，查看分组金额合计和记录数。

未应用筛选方案时，预期汇总如下：

| 地区 | 金额合计 | 记录数 |
|---|---:|---:|
| 华东 | 150 | 2 |
| 华南 | 80 | 1 |

记录数是关联结果的行数（SQL `COUNT(*)`），不是去重订单数。若右表对同一 `订单号` 有多条匹配记录，左连接会展开为多行，金额合计和记录数也会按展开后的关联结果计算。

4. 在“数据质量与清理”中，将“质量检查数据表”设为 `orders`。在“筛选方案”中设置字段 `地区`、条件“等于”、匹配值 `华东`，输入方案名称后点击“保存为新方案”，再点击“应用方案”。回到“关联设置”，将左表筛选方案设为刚保存的方案，右表筛选方案保持“不筛选”，然后重新预览；汇总应只剩 `华东`，金额合计为 `150`、记录数为 `2`。
5. 保持筛选方案生效，使用现有“下载可执行 SQL”和“执行 SQL 并查看结果”入口，确认下载的 SQL 与执行结果也只包含这组指标。切回关联明细预览后，仍可使用“下载字段字典 Markdown”；该操作针对关联明细字段，不是单表分组汇总。SQL 在独立 SQLite 环境运行时，需要先导入同名 CSV 数据表并保留原字段名，详情见[双表关联预览](#双表关联预览)。

完成后按 `Ctrl-C` 停止服务。导入数据默认保存在仓库根目录的 `.demo-data/`；如需使用其他目录，可在启动前设置 `WAREHOUSE_STUDIO_DATA`，例如：

```bash
WAREHOUSE_STUDIO_DATA="$TMPDIR/warehouse-metric-data" python3 -m warehouse_demo --serve --host 127.0.0.1 --port 8000
```

### 本地入口怎么选

- `/studio`（<http://127.0.0.1:8000/studio>）：导入并探查 CSV、审核蓝图、编译执行 SQLite、比较模型版本与导出模型关系，操作见[导出模型血缘](#导出模型血缘)。
- `/join-datasets`（<http://127.0.0.1:8000/join-datasets>）：上传自己的 CSV，进行数据预览、字段画像、双表关联、关联结果维度汇总和分析；首次汇总按上面的步骤操作。
- `/demo`（<http://127.0.0.1:8000/demo>）：查看离线演示数据、建模与质量诊断等工作流，不是上传 CSV 的入口。若只想在终端运行一次离线演示，可执行 `python3 -m warehouse_demo`，此命令不会启动网页服务。

关联两张已导入表时，可在 Studio 选择并探查 CSV 后点击“将 CSV 导入关联工作台”，导入本次选择的全部 CSV 并自动预选前两张表；也可直接打开“关联预览”。单表和复合键关联、结果核对与下载方式见[双表关联预览](#双表关联预览)。

常用的筛选方案操作位于数据表预览的“筛选方案”区域：设置条件后保存命名方案，刷新或重新打开数据集后应用方案；方案也支持重命名和删除，筛选结果可继续预览并下载完整 CSV。对应的真实 CSV 冒烟验证命令为：

```bash
python3 scripts/smoke_query_presets.py
```

## v0.2 可操作的完整链路

| 功能 | 实际行为 |
|---|---|
| 导入自己的数据 | 五份 UTF-8 电商 CSV；先验证表头、整数范围、主键、日期与外键，再落入 SQLite；来源保存 SHA-256 |
| 分层建模 | ODS/DIM/DWD/DWS/ADS 共 10 个模型，20 条真实 DDL/索引语句，金额粒度检查 |
| 数据预览 | 源表与结果表的只读分页；SQLite `mode=ro` 和 `query_only`，仅允许已知表，不接受任意 SQL |
| 字段画像 | 在数据质量页按名称或类型筛选字段，查看空值比例、唯一值、常见取值和数值范围；字段可定位回原表，并可下载 CSV 或 Markdown 概览 |
| 字段拆分与拼接 | 按指定分隔符把一个字段拆成可命名的新列，或按指定顺序拼接多个字段；先看实际样本预览，再确认应用，原字段保留，新字段进入后续预览、分析和 CSV 下载 |
| 数据透视表 | 从已导入 CSV 选择行字段、列字段和求和/平均值/计数，查看交叉汇总及行列总计，并下载 CSV |
| 数据图表与图片下载 | 从已导入的 CSV 选择分类字段和数值字段，按分类汇总后生成柱状图或折线图，在数据页面预览并下载 PNG |
| 字段分组汇总 | 在数据预览中选择分组字段、统计字段和数量/求和/平均值/最大值/最小值，实时查看各组记录数与统计值，支持表格、柱状图和汇总 CSV 下载 |
| 双表关联预览与放大检查 | 从 Studio 的 CSV 导入与表预览进入，选择单字段或复合键及左连接/内连接，检查匹配与未匹配行、重复键展开结果和关联前后行数及数值总和，查看匹配倍数分布与只读核实 SQL，执行生成 SQL，并下载完整 CSV 和 SQL |
| 关联结果维度指标汇总 | 对双表关联结果按业务维度分组，汇总数值字段并统计关联结果行数；支持沿用已应用的数据筛选方案，查看、执行和下载对应 SQL |
| 模型字段字典与建表 SQL | 通过 `warehouse-model-export` 和 `warehouse-model-dictionary` 命令读取模型 JSON 或模型目录，生成字段字典 CSV/JSON、Markdown 说明或 SQLite `CREATE TABLE` SQL |
| 模型关系 Mermaid 导出 | 从已编译蓝图预览、复制与下载表级关系图；节点显示表名及已声明字段名，区分来源读取与显式关联键，无关系时仍保留表节点 |
| Studio 模型 SQL 预览 | 从当前蓝图或已保存版本选择模型与 SQL 方言，预览、复制或下载 SQL；只生成脚本，不执行、不落表或创建版本 |
| Studio 模型查询结果预览 | 选择已保存的编译版本和模型，查看结果字段、样例行及行数；无结果和查询失败时显示相应反馈 |
| 已保存模型字段说明书 | 在 Studio 已保存模型依赖详情中选择版本和模型，查看字段名、类型与已有说明，并下载 Markdown |
| 字段说明书 | 为已导入 CSV 查看字段类型、空值比例和示例值，编辑中文字段名及业务说明，并导出 CSV 或 Markdown |
| 样例数据质量预览与清理 | 在 CSV 导入页查看空值、整行重复及可识别的格式问题，选择清理规则后预览并下载完整 CSV，原始导入表保留查看 |
| dbt 模型草稿 | 基于已导入 CSV 选择字段、确认类型、设置模型名和主键候选，预览可编辑 SQL 与 `schema.yml`，并下载 ZIP |
| SQL 结果预览 | 编辑模型 SQL 时直接查询当前工作区已导入的样例数据，查看结果行和列类型，可重新运行并下载结果 |
| 质量诊断 | 26 项检查、金额异常订单证据、沿血缘计算受影响模型；失败运行也保留用于调查 |
| 模型字段质量概览 | 在 `/demo` 运行离线演示后选择已落表模型，按字段查看空值率、唯一值数量和示例值 |
| 历史与对比 | 重启后重新打开结果，比较两次运行的行数、实收/应收、检查变化及 CSV 指纹 |
| 快照复检 | 对现有数据库重新只读校验，检测其 SHA-256 是否变化；初始报告保持不变 |
| 执行轨迹 | source → explore → plan → materialize → validate → diagnose 的真实阶段、耗时、状态与摘要 |
| 导出 | 可将一次运行中选定的源数据表和模型结果导出为多工作表 Excel；另提供 SQL、JSON、HTML、Mermaid 血缘及 SQLite 完整 ZIP |
| 故障回归 | 12 个可重复的合成案例，分别检查金额漂移、丢行、重复粒度、空键、孤儿记录等 |

这里的 CSV 导入服从明确的五表电商契约，不是任意领域的自动建模；本地诊断来自 SQL 证据，不声称已经识别所有业务根因。完整操作与面试能力对应见 [功能与验证地图](docs/capabilities.md)。

## 双表关联预览

在 Studio 选择并探查 CSV 后，点击“将 CSV 导入关联工作台”会导入本次选择的全部 CSV，并自动预选前两张表；也可从分析导航打开“关联预览”（`/join-datasets`）并上传 CSV。选择左表、右表和连接方式后，每一行关联字段是一组相等条件，全部字段匹配才会合并，因此可用多个字段组成复合键；左连接保留左表全部记录，内连接只保留两侧均匹配的记录。字段选择器显示数据样例，预览会列出输入、匹配、未匹配和输出行数，并展示重复键产生的展开组合及未匹配样例。勾选需要的输出列后，可执行生成的 SQL 并查看结果，也可下载所选列对应的完整结果 CSV 或 SQL；同名字段默认按来源加后缀，也可在页面中自定义左右表后缀。

### 关联结果按业务维度汇总

关联预览完成后，可直接按关联结果中的业务维度汇总指标，不必先把结果导出再另行分析。选择分组字段和数值字段，指定求和方式后，页面会显示各组金额合计与关联结果记录数。筛选方案按源数据表生效；例如对 `orders` 应用 `地区 = 华东` 后，关联结果汇总、下载的可执行 SQL 和 SQL 执行结果都会使用筛选后的记录。上方快速开始提供了完整的两份 CSV 操作步骤和预期数值。

记录数统计关联结果行（`COUNT(*)`），而非按业务键去重计数。若右表存在重复关联键，一条左表记录可能展开成多条关联结果，因此记录数及数值合计都会基于展开后的结果计算。切回关联明细预览后仍可下载字段字典 Markdown；字段字典描述的是明细列，不会替代此处的维度指标汇总。

运行 `bash scripts/smoke_metric_summary.sh` 可回归关联维度汇总、筛选方案及 SQL 结果。脚本会保留运行日志、浏览器截图、导出的 SQL 和核对产物；实际产物目录以脚本运行时打印的信息为准。

### 关联放大检查

选好两张表和关联字段后，可在关联配置下方的“关联扇出分析”中选择数值来源表及数值字段，再点击“分析关联扇出”。分析沿用当前关联键和连接方式，展示左表、右表和关联结果的行数，并比较所选来源表与关联结果中的数值总和。匹配倍数分布按每条左表记录匹配到的右表行数统计。重复关联键表列出键值、左右两侧记录数和展开结果行数，便于核实多对多键造成的行数或金额放大。面板同时提供只读验证 SQL，可复制到 SQLite 核对关联结果的行数与数值总和。该检查不会自动改写业务 SQL。

运行 `bash scripts/smoke_join_fanout.sh` 可通过 HTTP 上传小型 CSV，检查扇出指标、匹配倍数、重复键、只读 SQLite 验证 SQL 和 `/execute` 结果。脚本覆盖一对多关联将金额总和从 150 放大到 250，以及唯一键关联保持 150 的场景。

## 关联指标影响（join metric impact）

### 适用对象

该功能面向数仓、BI 和数据分析人员，用于核对一对多或多对多关联是否改变了订单金额、收入等指标。它读取两份本地 CSV，在关联后重新计算指定数值字段，并把扇出证据放在同一份报告中。

### 指标口径

- 来源表行数和指标总和来自选择的度量来源表；来源与关联结果均按行计数，不按业务键去重。
- 关联结果行数是连接结果的 `COUNT(*)`，指标总和按展开后的关联结果重新求和。
- 影响差值为“关联结果总和 - 来源表总和”。
- 放大比例为“关联结果总和 / 来源表总和”，以倍数表示，例如 `1.666…` 表示约 `1.666` 倍；来源总和为零时比例为空。
- 匹配倍数按每条左表记录匹配到的右表行数统计，未匹配记录计为 0 倍。重复键清单列出键值、两侧行数和展开后的行数。
- `impact_breakdown` 分别核算重复匹配增加的行数与金额、未匹配记录被丢弃造成的行数与金额变化；`left` 会保留未匹配左表行，`inner` 会丢弃它们。

### 功能范围

使用本地 UTF-8 CSV 和模型 JSON 中指定的关系（或兼容旧模式的 `--key 左字段=右字段`）进行单键等值关联，支持 `inner` 和 `left`。模型模式要求同时提供 `--model`、`--relation`，且只核对左表的一个数值字段；旧模式支持选择左表或右表的一个数值字段。报告以 JSON 写到标准输出，也可保存报告 JSON 和 SQLite 校验 SQL。工具将 CSV 导入内存 SQLite 并执行生成的只读查询，真实计算关联行数与指标总和；分析离线运行，不调用大模型服务或外部数据库，不会自动改写业务 SQL，也不替用户判断业务根因。输入文件、关系和度量字段由调用者明确指定。

### 复制即跑

下面使用仓库提供的扇出样例：右表中的 `C201` 出现两次，使一笔订单展开成两行。命令从仓库根目录执行；若已按“快速开始”安装项目，可直接使用正式命令入口。

```bash
impact_dir="$(mktemp -d "${TMPDIR:-/tmp}/warehouse-join-metric-impact.XXXXXX")"
warehouse-join-metric-impact \
  examples/join_impact/fanout_orders.csv \
  examples/join_impact/fanout_customers.csv \
  --model examples/join_impact/model.json \
  --relation orders_customers \
  --join-type left \
  --measure left:amount \
  --report-out "$impact_dir/report.json" \
  --sql-out "$impact_dir/verify.sql"
printf '报告：%s/report.json\n校验 SQL：%s/verify.sql\n' "$impact_dir" "$impact_dir"
```

本例核对左表 `orders.amount`：来源订单为 3 行、金额合计 230；`C201` 的重复客户记录使关联结果变为 4 行、金额合计 330，差值为 100、比例约为 1.4348。改用 `--join-type inner` 时本例数值相同，因为三笔订单都有匹配客户。切换到 `normal_` 文件可验证一对一场景保持 3 行 / 330；切换到 `unmatched_` 文件后，左连接为 3 行 / 260，内连接为 2 行 / 200（丢弃客户键为 `C399` 的订单 `U-3003`，金额为 60）。完整样例说明见 [关联指标影响示例](examples/join_impact/README.md)。

报告核心字段包括 `measure`、`join_type`、`key_pairs`、`left`、`right`、`joined`、`delta`、`ratio`、`match_count_distribution`、`duplicate_keys`、`duplicate_key_count`、`unmatched_left_rows`、`expanded_left_rows`、`impact_breakdown` 和 `verification_sql`。`left`、`right` 与 `joined` 均包含 `row_count` 和 `sum`；未选作指标来源的表，其 `sum` 为 `null`。匹配倍数项使用 `matches`、`left_rows`，重复键项包含 `key`、`left_count`、`right_count` 和 `output_rows`。CLI 还会补充输入文件名、输出文件名、`scope` 和 `summary`。生成的只读验证 SQL 可在 SQLite 中独立执行：本例需将两份 CSV 分别导入模型关系指定的 `orders`、`customers` 表并保留原字段名，而不是按 `fanout_` 文件名建表；查询会核对关联行数和指标总和。

### 模型恢复核验

排查失败 run `50823004288`（提交 `09fb29e59be1096de8d7b81a77c379be6b1382bd`）时，在该提交的本地重放中首先复现了 `tests/test_join_metric_impact.py::test_one_to_one_join_preserves_measure_total` 失败：`_measure_expression` 调用未定义的 `_quote_identifier`，抛出 `NameError`。当前实现已对齐 SQLite 标识符引用函数的导入别名。此结论来自本地重放，不等同于取得该 run 的原始 GitHub traceback。

本地复现使用该完整提交的临时归档，命令为 `python -m pytest tests/test_join_metric_impact.py::test_one_to_one_join_preserves_measure_total -q --tb=short`。失败输出定位到 `warehouse_modeling_agent/join_metric_impact/core.py:235` 的 `_quote_identifier(column)` 调用，并以 `NameError: name '_quote_identifier' is not defined` 结束；pytest 汇总为 `1 failed`。修复后的当前提交运行同一用例通过。

从仓库根目录执行下列恢复检查，需要 Python 3.11+、可用的 `pip` 和 `venv`，并确保 `pip` 能取得项目构建依赖；不需要浏览器、大模型凭证或业务数据库。脚本复制样例和源码，在仓库外构建并安装 wheel，再调用正式 CLI，不修改仓库样例。

```bash
python3 scripts/smoke_warehouse_model_recovery.py
```

人工核对预期：`normal_orders.csv` 的三笔金额为 `100 + 150 + 80 = 330`；`report.json` 的 `left`、`joined` 都应为 `row_count: 3`、`sum: 330`，`delta` 为 `0`、`ratio` 为 `1`。脚本还会将导出的 `verify.sql` 在独立 SQLite 只读连接中执行，`sqlite-result.json` 应为 `{"joined_row_count": 3, "joined_sum": 330}`。

脚本会打印证据目录，默认保留在 `$TMPDIR/warehouse-model-recovery-artifacts-*`（未设置 `TMPDIR` 时使用系统临时目录），也可用 `--artifacts-dir 目录` 指定。成功或失败都会保留已有的报告、SQL、输入副本及 `command-logs/`；检查失败时先看 `verification.json` 和命令的 `stderr` 日志。临时安装环境会自动清理。

本轮实跑记录（2026 年 12 月 21 日，Python 3.12.3）：正式 CLI 安装到临时虚拟环境后，`python scripts/smoke_warehouse_model_recovery.py` 输出 `status: passed`、`source_amounts: [100, 150, 80]`、`joined_rows: 3`、`joined_sum: 330`、`delta: 0`、`ratio: 1.0`；独立 SQLite 查询得到 `{"joined_row_count": 3, "joined_sum": 330}`，stderr 为空，输入副本与仓库样例一致。逐条命令及返回码记录在 [烟测执行记录](docs/ci-recovery/join-metric-impact-2026-12-21/artifacts/command-logs/commands.jsonl)，最终报告和 SQLite 结果也保存在同目录的 `artifacts/` 下。

当前工作区的 `python -m pytest tests -q` 得到 `1263 passed, 670 warnings`。该记录只表示本地测试结果，不代表远端 Verify workflow 的全部 job 已通过。

### 网页端关联恢复核验

仓库提供了包含跨租户同号客户、重复关联键、空关联键、未下单客户和孤儿订单的示例：[订单与客户 CSV 说明](examples/join-workbench/README.md)。公开样例中的客户、订单、姓名、编号和金额均为虚构数据。点击“载入订单与客户示例”后，页面会自动以 `tenant_id` 和 `customer_id` 两列组成复合键。按复合键关联时，客户表左连接订单表得到 11 行，内连接得到 8 行；其中有 3 条客户记录、2 笔订单未匹配，空关联键不会互相匹配，北区重复客户键展开为 4 行。只按 `customer_id` 关联会把不同租户混在一起，左连接变为 19 行、内连接变为 16 行。

“执行 SQL 并查看结果”会从已保存的两份 CSV 在内存 SQLite 中建表，运行服务端按当前关联配置生成的 SQL，只允许查询，并显示实际行数和最多 100 行结果。下载的 SQL 可在其他 SQLite 执行环境运行：表名取上传 CSV 文件名并去掉 `.csv` 后缀，例如 `customers.csv` 对应 `"customers"`、`orders.csv` 对应 `"orders"`；需先将相同 CSV 导入这些同名表并保留原字段名。SQL 会保留连接方式、关联字段和勾选的输出列，输出别名与下载 CSV 的表头一致。运行 `python3 scripts/smoke_join_preview.py` 会经网页入口导入订单与客户示例 CSV，预览并实际执行生成的 SQL，核对执行结果与完整 CSV；同时检查导出 SQL 在只读 SQLite 数据库中的完整结果。输入文件、各场景结果 CSV、SQL 和预览 JSON 保存在 `$TMPDIR/join-preview-smoke-artifacts.*`（未设置 `TMPDIR` 时使用系统临时目录），脚本会打印实际目录。

运行网页端关联恢复检查前，需要 Python 3.11+、Node.js 20+/npm、已安装的看板 Vite 和 Playwright 依赖，以及预装的 Playwright Chromium。脚本会复用现有依赖和浏览器，自行构建看板并启动临时本地服务：

```bash
bash scripts/smoke_join_preview_recovery.sh
```

脚本默认从 `$HOME/.cache/ms-playwright` 复用 Chromium；若预装浏览器位于自定义位置，运行时设置 `PLAYWRIGHT_BROWSERS_PATH` 指向该目录。脚本用浏览器上传 [`examples/join-workbench/`](examples/join-workbench/) 中的客户与订单 CSV，在关联页面选择 `tenant_id` 和 `customer_id` 组成复合键，预览左连接并执行页面生成的 SQL。它会检查 7 条客户和 8 笔订单产生 11 行结果，再核对页面预览、SQL 执行结果和独立只读 SQLite 查询的行内容（不要求结果顺序一致），也不访问外部服务。截图、服务器日志、查询 SQL、预览与执行 JSON 及独立 SQLite 核对结果保存在 `$TMPDIR/join-preview-recovery.*`（未设置 `TMPDIR` 时使用 `/tmp/join-preview-recovery.*`；也可用 `JOIN_PREVIEW_RECOVERY_ARTIFACT_DIR` 指定目录）下，脚本结束时会打印实际目录，失败时也会保留诊断产物。

也可通过中文命令行帮助直接关联两份 CSV。下面的示例以租户和客户编号组成复合键，生成左连接结果 CSV 与对应 SQL：

```bash
python3 -m warehouse_modeling_agent.join_preview --help
python3 -m warehouse_modeling_agent.join_preview examples/join-workbench/customers.csv examples/join-workbench/orders.csv \
  --key tenant_id=tenant_id --key customer_id=customer_id --type left \
  --csv-out /tmp/customer-orders.csv --sql-out /tmp/customer-orders.sql
```

命令会打印匹配统计、未匹配记录、重复键展开样例和有限行数的结果预览；省略 `--column` 时导出全部结果字段，也可重复指定 `--column left:customer_id` 或 `--column right:order_id` 选择输出列。结果 CSV 与 SQL 写入 `--csv-out` 和 `--sql-out` 指定的位置。

定向检查命令如下。网页冒烟会检查或按需构建看板，通过 HTTP 打开关联页面并上传包含重复键、空关联键和未匹配记录的客户与订单示例 CSV，运行单键和复合键的左连接与内连接，再把执行结果和完整 CSV 对账；它不访问外部服务。单元测试和敏感数据回归测试使用项目的开发及 Live 依赖环境。Linux 或 macOS 可将虚拟环境放在临时目录并运行以下命令安装依赖，Windows 安装步骤见“配置 Live”：

```bash
export TMPDIR="${TMPDIR:-/tmp}"
python3 -m venv "$TMPDIR/venv"
. "$TMPDIR/venv/bin/activate"
python -m pip install -r requirements.txt
python3 scripts/smoke_join_preview.py
python3 -m pytest tests/test_join_preview.py tests/test_join_workbench.py -q
python3 -m pytest tests/test_sensitive_samples.py tests/test_sensitive_api_output.py -q
```

关联 SQL 针对仓库现有的只读 SQLite 查询引擎生成。它保留 Python `strip()` 对应的空白键清理、空键不互相匹配、left/inner 语义和所选输出列；将 SQL 用于其他引擎时，应先确认其 SQLite 函数和标识符引用兼容性。

## 导出模型字段字典与建表 SQL

数仓建模和数据开发人员可用 `warehouse-model-export` 读取本机的模型定义 JSON，把字段类型、业务说明和来源导出为 CSV，供分析、报表和数据治理同事查阅。

### 安装导出命令

在 Linux 或 macOS 的 Bash 中进入仓库根目录，使用 Python 3.11 或更高版本创建虚拟环境。安装项目基础依赖即可注册 `warehouse-model-export` 和 `warehouse-model-dictionary`。

```bash
warehouse_repo="$PWD"
warehouse_export_dir="$(mktemp -d "${TMPDIR:-/tmp}/warehouse-model-export.XXXXXX")"
python3 -m venv "$warehouse_export_dir/venv"
. "$warehouse_export_dir/venv/bin/activate"
python -m pip install .
```

### 用样例导出字段字典 CSV

虚构样例的 `models` 数组包含 `orders_daily` 和 `inventory_snapshot`。每个模型通过 `name` 指定名称，通过 `fields` 定义字段。[查看样例输入](examples/model_dictionary/models.json)

保持虚拟环境启用，在同一终端的仓库根目录执行以下命令。

```bash
warehouse-model-export examples/model_dictionary/models.json --model orders_daily --format csv --output "$warehouse_export_dir/orders_daily-field-dictionary.csv"
warehouse-model-export examples/model_dictionary/models.json --all-models --format csv --output "$warehouse_export_dir/all-models-field-dictionary.csv"
```

命令成功后会显示 CSV 的绝对路径。`orders_daily-field-dictionary.csv` 包含 `orders_daily` 的 4 条字段记录。`all-models-field-dictionary.csv` 包含两个模型的 7 条字段记录，按输入中的模型和字段顺序排列。

可对照仓库中的[单模型导出 CSV 样例](examples/model_dictionary/orders_daily-field-dictionary.csv)和[全部模型导出 CSV 样例](examples/model_dictionary/all-models-field-dictionary.csv)。

在 Excel 等表格软件中，按 UTF-8 编码和逗号分隔符导入文件。每个字段对应一条记录，表头依次为 `模型名`、`字段名`、`类型`、`可空`、`默认值`、`描述` 和 `来源位置`。例如，`order_id` 的来源位置为 `ods_orders.order_id`，`customer_note` 描述中的逗号、引号和换行会保留在一个单元格内。缺失的字段说明、来源和默认值以空单元格表示，显式声明的默认值 `null` 会显示为 `null`。

使用自己的模型时，将示例中的 JSON 路径和 `--model` 的值替换为实际文件和模型名。输入也支持单个模型对象，此时可省略 `--model`。`--all-models` 仅适用于 `--format csv`，与 `--model` 互斥。`--output`（或 `--out`）指定文件路径，省略时写到标准输出。用 `warehouse-model-export --help` 查看完整参数。

### 按目录导出模型 Markdown 字典

`warehouse-model-dictionary` 默认生成 Markdown。输入目录时，它按文件名顺序读取该目录下一级的 `*.json` 文件；每个文件可包含一个模型对象，也可包含 `{"models": [...]}`。未指定 `--model` 时会按读取顺序输出全部模型，并以分隔线区分模型；指定 `--model` 时按模型名精确选择单个模型。`--output` 指定 Markdown 文件路径，省略时写到标准输出。目录中的 JSON 文件需要使用字段模型格式，不包含多表建表蓝图。

以下命令从仓库根目录读取合成样例；安装环境和临时输出目录沿用本节前面的设置。

```bash
warehouse-model-dictionary examples/model_dictionary --output "$warehouse_export_dir/model-dictionary.md"
warehouse-model-dictionary examples/model_dictionary --model orders_daily --output "$warehouse_export_dir/orders_daily.md"
```

目录还提供字段字典 CSV 的单模型和全模型样例；输入内容及 Markdown 导出步骤见[模型字典样例说明](examples/model_dictionary/README.md)。使用自己的数据时，请确认 JSON 不包含未脱敏的敏感信息。

### 其他导出格式

`--format` 支持 `json`、`markdown`、`csv` 和 `sql`，默认导出规范化的 JSON 字段字典。输入路径可用 `-` 从标准输入读取。字段可带类型、说明（`comment`，也接受 `description`）、来源、是否可空、默认值（`default_value` 或 `default`）和主键标记。来源位置可由 `source_table`、`source_column` 和 `source_expr` 组成。

Markdown 字段表保持字段顺序，并展示模型说明和关联关系。缺失的字段说明和来源显示为 `（未提供）`，缺失默认值显示为 `（无默认值）`。

对上面的字段模型（`name` / `fields` 或 `models`）输入，`sql` 生成 SQLite 兼容的 `CREATE TABLE`，包含字段类型、非空约束和主键。指定 `--model` 时只输出选定模型。省略 `--model` 时按 `depends_on` 稳定排序并输出全部模型，数组外声明为依赖的表视为外部数据源。模型间存在循环依赖时导出报错。需要依据启用的外键关系生成 DDL 时，使用下方顶层 `tables` / `relationships` 输入。

### 首次安装后从仓库外导出

保持虚拟环境启用，切换到上面创建的临时目录，再用样例 JSON 的绝对路径运行命令。

```bash
cd "$warehouse_export_dir"
warehouse-model-export "$warehouse_repo/examples/model_dictionary/models.json" --all-models --format csv --output from-outside/all-models-field-dictionary.csv
```

命令会自动创建 `from-outside` 输出目录。

### 按蓝图依赖顺序导出 SQLite DDL

有序多表导出使用顶层 `tables` 和 `relationships`，不是字段字典的 `models[]`。下面的虚构蓝图故意先声明子表 `orders`，再声明父表 `customers`；启用的关系依赖会让导出 SQL 将父表排在子表之前，并在子表上生成外键。此示例沿用上面已安装并激活的虚拟环境，当前目录为临时示例目录：

```bash
cat > "$PWD/orders-blueprint.json" <<'JSON'
{
  "tables": [
    {
      "name": "orders",
      "layer": "ODS",
      "source": "orders_source",
      "columns": [
        {"name": "order_id", "type": "integer", "nullable": false},
        {"name": "customer_id", "type": "integer", "nullable": false}
      ]
    },
    {
      "name": "customers",
      "layer": "ODS",
      "source": "customers_source",
      "columns": [
        {"name": "customer_id", "type": "integer", "nullable": false},
        {"name": "customer_name", "type": "text"}
      ],
      "primary_key": ["customer_id"]
    }
  ],
  "relationships": [
    {
      "source_table": "orders",
      "source_columns": ["customer_id"],
      "target_table": "customers",
      "target_columns": ["customer_id"],
      "enforce": true
    }
  ]
}
JSON

warehouse-model-export "$PWD/orders-blueprint.json" --format sql --dialect sqlite \
  --output "$PWD/orders-schema.sql"
grep -n '^CREATE TABLE' "$PWD/orders-schema.sql"
{
  printf 'PRAGMA foreign_keys = ON;\n'
  cat "$PWD/orders-schema.sql"
  printf 'PRAGMA foreign_keys;\n'
  printf 'PRAGMA foreign_key_list("orders");\n'
  printf '.schema\n'
} | sqlite3 "$PWD/orders-demo.sqlite"
```

`sqlite3` 是本地命令行客户端，需已安装。第一条检查会显示实际 `CREATE TABLE` 顺序；执行脚本在创建表前启用当前连接的外键检查，随后输出 `1` 和 `orders` 的外键映射，并显示表结构。未设置 `"enforce": true` 的关系不会生成外键，也不参与依赖排序；关系两端必须是蓝图中已声明的表，表依赖成环或使用外部关系端点都会使导出失败。外部端点会以 `错误：关系引用了当前蓝图之外的表，无法生成有序建表 SQL` 提示并返回非零状态；有效 SQL 为每条建表语句添加终止符，可直接交给 SQLite 执行。若有多个表同轮可创建，则按 `tables` 中的声明顺序输出。SQLite 应用程序也需在各自连接上启用 `PRAGMA foreign_keys = ON`，外键约束才会实际执行。

以下命令先回到仓库根目录，再依次验证多模型字段字典、JSON 与建表 SQL、隔离安装后的四种导出格式、依赖有序 SQLite DDL 和模型差异报告。导出与比较过程仅处理本地文件，安装验证需要从已配置的 Python 包索引获取构建工具和基础依赖。脚本使用临时模型，不改动项目数据。

```bash
cd "$warehouse_repo"
python scripts/smoke_data_dictionary.py
python3 scripts/smoke_model_artifact_export.py
python3 scripts/smoke_installed_model_exports.py
python3 scripts/smoke_ordered_ddl_export.py
```

## 模型版本差异

Studio 可比较已保存的模型快照；不启动看板时，也可使用两个职责不同的本地 CLI：`warehouse-model-version-diff` 比较前后模型版本、列出结构与依赖变化并估算表级下游影响；`warehouse-model-diff` 比较字段契约，并可生成 PostgreSQL 迁移草稿。两者都不连接数据库或修改模型输入。

### warehouse-model-version-diff

该命令比较模型结构与下游影响：

该 CLI 可接收模型 JSON 文件或目录。目录只读取顶层 `*.json` 文件并合并其中的模型；每份 JSON 可包含 `tables` 数组和可选的 `relationships` 数组，也可使用 Studio 导出的 `blueprint` 包装对象，或单个含 `name` 与 `columns`/`fields` 的模型对象。示例使用两份合成版本目录，不需要先在 Studio 创建版本。

首次使用时，在仓库根目录安装项目并注册命令（要求 Python 3.11 或更高版本，含 `venv`；无需 Node.js、npm、看板构建、模型服务或数据库）：

```bash
python3 --version
MODEL_VERSION_DIFF_DIR="$(mktemp -d "${TMPDIR:-/tmp}/warehouse-model-version-diff.XXXXXX")"
python3 -m venv "$MODEL_VERSION_DIFF_DIR/venv"
. "$MODEL_VERSION_DIFF_DIR/venv/bin/activate"
python -m pip install .
```

在仓库根目录比较示例版本，默认输出中文差异清单：

```bash
warehouse-model-version-diff \
  examples/model_version_diff/before \
  examples/model_version_diff/after
```

添加 `--json` 可输出机器可读报告；`--output FILE` 将当前所选格式写入文件并自动创建父目录，省略时写到标准输出：

```bash
warehouse-model-version-diff \
  examples/model_version_diff/before \
  examples/model_version_diff/after \
  --json \
  --output "$MODEL_VERSION_DIFF_DIR/model-version-diff.json"
python -m json.tool "$MODEL_VERSION_DIFF_DIR/model-version-diff.json"
```

报告包含表、字段、依赖和关系变化，并分别列出变更前、变更后的下游模型及依赖距离。下游范围根据表级 `source` 依赖估算，不代表精确字段血缘；未解析来源也会单独提示。示例中 `ods_orders.amount` 从可空 `INTEGER` 改为非空 `BIGINT`，同时新增 `new_field`、删除 `obsolete`；`dwd_orders` 的来源从 `ods_orders` 切换到 `ods_orders_archive`。因此 `ods_orders` 在变更前的下游链为 `dwd_orders`、`dws_orders`、`ads_orders`（距离 1、2、3），变更后不再有下游；归档表在变更后的下游链则为相同三层。比较成功（即使无差异）返回 `0`；路径、JSON 或模型定义无效时返回 `2`。该命令只读输入，不执行迁移。

运行 `python3 scripts/smoke_warehouse_model_version_diff.py` 可验证安装后的正式 CLI、JSON 与中文输出、前后版本的下游变化、零差异和错误输入处理。

### warehouse-model-schema-diff

`warehouse-model-schema-diff` 用于比较两份数仓 schema 快照中的模型字段。它读取本地 JSON 文件或目录，不连接数据库，不执行迁移，也不修改输入文件。命令别名 `warehouse-schema-diff` 提供相同功能。

正式命令由 `pyproject.toml` 的 `project.scripts` 注册到 `warehouse_demo.schema_diff_cli:main`，以仓库中的源代码为准；`build/` 和 `dist/` 中的打包副本不是 CLI 的维护入口。

首次使用时，在仓库根目录安装项目。Python 3.11 或更高版本需要包含 `venv`：

```bash
SCHEMA_DIFF_DIR="$(mktemp -d "${TMPDIR:-/tmp}/warehouse-model-schema-diff.XXXXXX")"
python3 -m venv "$SCHEMA_DIFF_DIR/venv"
. "$SCHEMA_DIFF_DIR/venv/bin/activate"
python -m pip install .
```

使用两份 JSON 文件进行比较：

```bash
warehouse-model-schema-diff \
  examples/schema_diff/before.json \
  examples/schema_diff/after.json
```

默认输出中文终端报告。示例数据会显示一项新增、一项删除和一项类型修改：

```text
数仓 Schema 差异报告
摘要：新增 1，删除 1，修改 1，共 3 项

模型 | 字段 | 变更 | 变更前类型 | 变更后类型
--- | --- | --- | --- | ---
orders | amount | 修改 | DECIMAL(10,2) | DECIMAL(18,2)
orders | currency | 新增 | — | VARCHAR(3)
orders | legacy_status | 删除 | VARCHAR(16) | —
```

`before` 和 `after` 也可以是目录。命令会按文件名排序读取目录顶层的 `*.json` 文件，并合并每个文件的 `models` 数组：

```bash
warehouse-model-schema-diff \
  examples/schema_diff/before \
  examples/schema_diff/after
```

参数说明如下：

| 参数 | 说明 |
|---|---|
| `变更前快照` | 变更前的 JSON 文件或目录。 |
| `变更后快照` | 变更后的 JSON 文件或目录。 |
| `--json` | 输出机器可读 JSON，省略时输出中文终端表格。 |
| `--output PATH`、`--out PATH` | 将当前格式写入 `PATH`，自动创建父目录。输出路径不能与任一输入路径相同。 |
| `--help` | 显示命令用法和参数说明。 |

输入快照的顶层结构使用 `models` 数组，每个模型使用 `name` 和 `fields`，字段使用 `name` 与 `type`：

```json
{
  "models": [
    {
      "name": "orders",
      "fields": [
        {"name": "order_id", "type": "BIGINT"},
        {"name": "amount", "type": "DECIMAL(10,2)"}
      ]
    }
  ]
}
```

`--json` 可直接输出到标准输出，也可以保存为报告文件：

```bash
warehouse-model-schema-diff \
  examples/schema_diff/before.json \
  examples/schema_diff/after.json \
  --json \
  --output "$SCHEMA_DIFF_DIR/schema-diff.json"
python -m json.tool "$SCHEMA_DIFF_DIR/schema-diff.json"
```

JSON 报告包含 `summary` 和 `changes`。`summary` 的 `added`、`removed`、`modified`、`total` 分别统计新增、删除、修改和全部变更数量。每项 `changes` 至少包含 `model`、`field`、`change`、`before_type` 和 `after_type`，其中 `change` 可取 `added`、`removed` 或 `modified`，不存在的一侧类型使用 `null`：

```json
{
  "summary": {"added": 1, "removed": 1, "modified": 1, "total": 3},
  "changes": [
    {
      "model": "orders",
      "field": "currency",
      "change": "added",
      "before_type": null,
      "after_type": "VARCHAR(3)"
    }
  ]
}
```

字段两侧都存在且类型相同的项不会出现在 `changes`。将同一份文件作为两个输入可检查无变更情况：

```bash
warehouse-model-schema-diff \
  examples/schema_diff/before.json \
  examples/schema_diff/before.json
```

此时摘要中的四个计数均为零，终端会显示 `未发现 schema 变更。`

成功比较（包括无变更）返回 `0`。输入路径不存在、JSON 无效、schema 结构无效、输出路径不可写或输出路径覆盖输入时返回 `2`。

### warehouse-model-diff

该命令比较字段契约，并可生成 SQL 迁移：

与上面的版本比较命令不同，`warehouse-model-diff` 面向单个模型定义 JSON 的结构/字段契约差异；`--migration` 生成的 PostgreSQL SQL 草稿也只属于此命令。它不会报告版本变更前后的下游影响。输入的顶层包含 `tables` 和 `relationships`，每张表的字段放在 `columns` 中；不需要先在 Studio 创建版本。

### CLI 安装与比较

安装要求 Python 3.11 或更高版本（含 `venv`），无需 Node.js、npm、看板构建或 `live` 扩展依赖。首次安装需要获取构建和运行依赖；安装完成后的比较不需要模型服务或数据库连接。在仓库根目录用 Bash 执行以下命令，确保 `python3` 指向符合版本要求的解释器：

```bash
python3 --version
MODEL_DIFF_DIR="$(mktemp -d "${TMPDIR:-/tmp}/warehouse-model-diff.XXXXXX")"
python3 -m venv "$MODEL_DIFF_DIR/venv"
. "$MODEL_DIFF_DIR/venv/bin/activate"
python -m pip install .
warehouse-model-diff \
  examples/model_field_changes/before.json \
  examples/model_field_changes/after.json \
  --output "$MODEL_DIFF_DIR/model-diff.json"
python -m json.tool "$MODEL_DIFF_DIR/model-diff.json"
```

`python -m pip install .` 会注册 CLI。以上命令始终在仓库根目录执行，将虚拟环境和生成的报告放在新的临时目录中，不修改两份输入或覆盖仓库中的[预生成差异报告](examples/model_field_changes/report.json)。后续 CLI 示例沿用该虚拟环境和 `MODEL_DIFF_DIR`。

| 参数 | 含义 |
|---|---|
| `before`、`after` | 两个位置参数，依次为变更前的基准模型和变更后的目标模型 JSON 路径。 |
| `--output FILE`（别名 `--out`） | 保存 UTF-8 报告，自动创建父目录；省略时将 JSON 写到标准输出。 |
| `--migration` | 改为生成 PostgreSQL 迁移 SQL 草稿；可与 `--output` 一起使用。 |
| `--help` | 查看命令用法与参数说明。 |

示例输入为[变更前模型](examples/model_field_changes/before.json)和[变更后模型](examples/model_field_changes/after.json)。预期 `summary` 为新增 1、删除 1、修改 1，共 3 项，均为 `订单` 表内的字段变化；表和关系均无变化。`field_contracts` 中的类型会规范化为大写：

| 字段 | 变更 | 变更前类型 | 变更后类型 |
|---|---|---|---|
| `订单.currency` | 新增 | — | `STRING` |
| `订单.legacy_note` | 删除 | `STRING` | — |
| `订单.amount` | 类型修改 | `DECIMAL` | `STRING` |

报告顶层包含 `summary`、`tables`、`fields`、`field_contracts` 和 `relationships`。`summary` 汇总表、字段和关系的变化数量，不重复计算 `field_contracts` 中的同一变化；`field_contracts` 用 `table` 和 `field` 标明模型归属及字段名，用 `change_types` 区分类型、可空性和来源等变化。新增项的 `before` 为 `null`，删除项的 `after` 为 `null`，修改项可对照完整前后值。未变化的 `order_id` 不会列入变更。

比较不会推断重命名，改名按删除旧项和新增项呈现；仅调整表或字段的数组顺序不会产生差异。新增或删除表中的字段也计入字段统计。要验证零差异，可把同一份模型同时作为前后输入：

```bash
warehouse-model-diff \
  examples/model_field_changes/before.json \
  examples/model_field_changes/before.json \
  --output "$MODEL_DIFF_DIR/no-changes.json"
python -m json.tool "$MODEL_DIFF_DIR/no-changes.json"
```

此时新增、删除、修改和总变化计数均为零，各变更列表为空。无论是否发现差异，成功比较的退出码都是 `0`；输入文件读取失败、JSON 格式无效或模型定义无效时返回 `2`。

### 从字段差异生成 SQL 迁移草稿

也可以将同一组模型定义差异输出为 PostgreSQL 方言的 SQL 草稿。当前覆盖已有表中的字段新增、删除、类型和可空性变更；表级和关系变更只给出警告，不自动生成对应迁移。新增字段会生成新增列语句，字段类型变更会生成类型调整语句，已删除字段会生成带有醒目标注的破坏性 `DROP COLUMN` 语句，需人工重点审阅。在仓库根目录执行：

```bash
warehouse-model-diff \
  examples/model_field_changes/before.json \
  examples/model_field_changes/after.json \
  --migration --output "$MODEL_DIFF_DIR/migration.sql"
cat "$MODEL_DIFF_DIR/migration.sql"
```

省略 `--output` 时，SQL 草稿写到标准输出；摘要、警告和破坏性操作提示写到标准错误。迁移 SQL 仅供预览和人工审阅；该 CLI 不连接数据库，也不会执行 SQL 或修改数据库。运行 `python scripts/smoke_model_migration_preview.py` 可冒烟验证迁移草稿的生成和预览行为。

窄终端示例使用两份真实模型定义，包含新增、删除和类型变更各一个长中文字段。下面的命令在仓库根目录运行；在 80 列终端中，正式 CLI 会完整显示字段名、变更类别和前后类型：

```bash
warehouse-model-diff \
  examples/model_field_changes/narrow_before.json \
  examples/model_field_changes/narrow_after.json \
  --output /tmp/narrow-model-diff.json
```

```text
字段变更（3 项）：
  字段：订单明细事实表.客户历史收货地址核验说明及地理编码扩展
  类别：新增
  变更前：—
  变更后：VARCHAR(3072) CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci
  字段：订单明细事实表.客户历史收货地址行政区划编码及收件偏好备注
  类别：类型变更
  变更前：VARCHAR(2048) CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci
  变更后：VARCHAR(4096) CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci
  字段：订单明细事实表.待清理的历史地址原始文本归档说明
  类别：删除
  变更前：TEXT CHARACTER SET utf8mb4 COLLATE utf8mb4_bin
  变更后：—
已导出到：/tmp/narrow-model-diff.json
下一步：使用文本编辑器打开该 JSON 文件查看模型结构变更。
```

要验证真实 wheel 安装、正式 CLI 和逐项核对结果，可在仓库根目录运行以下与 Verify 工作流相同的命令：

```bash
python3 scripts/smoke_model_field_changes.py
```

脚本会在 `TMPDIR` 下的临时目录创建隔离虚拟环境，启用 PEP 517 构建隔离来构建并安装项目 wheel，再通过已安装的 `warehouse-model-diff` 读取上述两份模型。它会核对新增、删除、类型修改、模型归属、前后类型、变化数量和未变字段排除；随后以同一份模型作为前后输入，实际导出独立的 `model_no_changes.json`，核对所有变化计数为零、字段及契约变更为空。两次导出完成后会统一核对临时输入与仓库样例的 SHA256，确认输入文件内容未被修改。完整命令日志和两份实际生成的 JSON 报告保存在运行结束时打印的临时证据目录中。

另运行以下窄终端冒烟，可验证正式 CLI 在 48、80、120 和 160 列 PTY 终端中的中文字段、变更类别及前后类型完整对应、没有截断，并确认仓库及临时输入文件的 SHA256 未变：

```bash
python3 scripts/smoke_narrow_terminal_review.py
```

离线复验时，可先下载构建依赖，再将 wheelhouse 路径传给同一命令；构建隔离仍保持启用：

```bash
wheelhouse="$(mktemp -d)"
python3 -m pip download --only-binary=:all: --no-deps --dest "$wheelhouse" 'setuptools>=75.0'
WAREHOUSE_BUILD_WHEELHOUSE="$wheelhouse" python3 scripts/smoke_model_field_changes.py
```

### Studio 中比较已保存版本

建模工作台（`/studio`，导航名称为“建模工作台”）会在每次成功编译后保存模型版本。可按以下步骤创建两版并比较：

1. 打开 `http://127.0.0.1:8000/studio`，导入或探查数据，检查蓝图；在“编辑蓝图 JSON”中调整表、字段或字段类型。
2. 点击“编译并执行 SQLite”。成功后会自动保存第一个版本。再编辑蓝图（例如修改字段类型或增删字段），再次点击该按钮，成功后保存第二个版本。若已有两个版本，可直接从下一步比较。
3. 在“模型版本差异”面板点击“刷新版本列表”（若列表尚未更新），在“变更前版本（左侧）”选择基准版本，在“变更后版本（右侧）”选择目标版本。版本选项包含 ID、创建时间、表数和字段数，便于确认所选版本。
4. 点击“比较模型版本”，查看新增、删除、修改的表、字段和关系。若两版内容相同，差异摘要为零。需要留存结果时，点击“下载 JSON 差异报告”。
5. 在“SQL 模型”中选择模型，点击“比较 SQL”，查看两版 SQL 的逐行差异。内容相同时，SQL 区域显示无变化。

版本比较只读取两份已保存的模型快照，并从快照内容生成用于对照的 SQL 文本；它不执行 SQL、不重新调用模型，也不修改版本或数据。创建版本的“编译并执行 SQLite”操作会在保存快照前编译并在本地 SQLite 中落表；若只需查看已有版本，比较时无需再次编译或调用模型。

### Studio 字段契约差异筛选与导出

在“模型版本差异”面板选择“变更前版本”和“变更后版本”，点击“比较模型版本”后，可按字段差异类型筛选新增、删除、类型、可空性和来源变化。类型比较字段类型，可空性比较 `nullable`，来源比较字段声明的来源表、来源列或来源表达式；新增和删除项则显示对应版本中的字段定义。

点击“下载字段契约 Markdown”或“下载字段契约 CSV”可留存或继续处理报告。下载包含本次比较的全部字段契约差异，不受页面当前筛选条件影响。报告会标明比较的版本，并包含模型名、字段名、差异类别及变更前后的字段契约值；Markdown 便于阅读审阅，CSV 将差异整理为表格行，便于排序和筛选。运行 `python scripts/smoke_model_schema_diff.py` 可通过临时模型版本验证 Studio 比较界面、字段筛选和 CSV 导出内容。

例如，比较 `dwd_orders` 的两个版本时，若 `total_amount` 从不可空改为可空且来源表达式由 `SUM(amount)` 改为 `SUM(net_amount)`，可分别筛选“可空性变化”和“来源变化”查看对应前后值；新版本增加的 `discount_code` 与删除的 `legacy_total` 可用新增、删除筛选查看。

### Studio 结构变更与下游影响预览

在“模型版本差异”中选择两个已保存版本后，字段差异会列出新增字段、删除字段，以及字段定义修改（包括类型变化）；比较面板中的“下载 JSON 差异报告”可留存这次比较结果。新增、删除字段和字段类型变更可在对应差异项直接预览下游影响：新增按变更后版本分析，删除和类型变更按变更前版本分析；结果列出受影响字段的位置、计算公式和依赖路径。也可在“字段级血缘与变更影响”面板中，选择一个要评估的已保存版本、模型表、字段和变更类型（删除、重命名或修改字段类型），点击“查询变更影响”；结果按受影响模型分组。两种查询都只读取版本快照并分析血缘，不执行 SQL，也不修改模型或数据。

可分别运行以下冒烟脚本验证 Studio 版本比较与 JSON 导出，以及已保存版本的下游影响分析：

```bash
python scripts/smoke_model_version_compare.py
python scripts/smoke_column_impact.py
python scripts/smoke_schema_change_preview.py
```

摘要下的“差异项定位”索引按表、字段、关系分组；点击链接或用键盘 Enter 可滚动至对应卡片并聚焦高亮。字段使用 `表名.字段名`，无名关系使用完整关联端点区分。删除项展示完整的“旧版定义”（包括已删除表的字段），新增项只展示变更后定义，修改项并排展示前后值。定义区可滚动查看完整 JSON。切换版本会清空旧结果，同版本不可比较，排序零差异时不显示定位索引。

### 本次比较使用的示例模型

浏览器冒烟脚本内置两行合成 `records` CSV（`id,amount,category`）。第一版编译 `ods_records`、`dim_records`，并声明一条无名 `id` 关联；第二版删除 `dim_records` 及关联，把 `ods_records.category` 改名为 `segment`、把 `amount` 从 `integer` 改为 `text`，并新增含三个字段的 `dim_records_audit`。差异不会推断重命名，而会呈现旧 `category` 删除、新 `segment` 新增；第三版只调整第二版的表和字段排序。

正向比较应为新增 5、删除 6、修改 1，共 12 项；反向为新增 6、删除 5、修改 1，共 12 项；第二版与第三版应为零差异。统计包含新增/删除表内的字段。冒烟还验证选择器显示左右版本 ID、时间与表/字段数，同版本保护、仅有一个版本时的提示、SQL 逐行反向对应，以及旧版 SQL 预览/复制/下载。2026 年 12 月 15 日的零售示例与 Mermaid 导出历史验收见[验收记录](docs/model-version-compare-acceptance.md)。

### 复制即跑

先在可用的 Python 虚拟环境中安装项目开发依赖并构建看板；确保 Playwright 默认浏览器缓存中已有与当前 Playwright 版本匹配的 Chromium。以下命令复用预装浏览器，不下载或安装 Chromium。若浏览器缓存在自定义位置，运行前将 `PLAYWRIGHT_BROWSERS_PATH` 设置为已有的 Playwright 浏览器缓存目录。脚本会创建临时数据目录和真实本地 HTTP 服务，经 profile 和三次 compile 后，用真实 Chromium 操作空态、版本不足提示、单版本 SQL 预览/复制/下载、正反向版本比较、字段新增/删除/类型变化及改名呈现、SQL 逐行差异、相同内容零差异、定位与 JSON 下载，并保留关键截图，最后清理临时服务。

```bash
python -m pip install -e '.[dev]'
cd dashboard
npm ci --ignore-scripts --include=optional
npm run build
cd ..
python scripts/smoke_model_version_compare.py --screenshots-dir "${TMPDIR:-/tmp}/model-version-compare-screenshots"
```

预期末尾输出如下：

```text
浏览器实跑通过：空版本、单版本提示、单版本 SQL 预览复制下载、字段新增/删除/类型变化、改名按删除新增、正反向 SQL 逐行比较、相同内容和定位截图均符合预期。
```

验证逐项对照真实 API 响应中的完整前后定义，覆盖表/独立删除字段/无名关系的鼠标及键盘定位、移动视口、反向值、切换版本清理、同版本保护和真实 JSON 下载；页面错误、`console.error` 及 HTTP 5xx 必须均为零。截图包括正向、删除关系定位、反向、排序零差异及同版本不可比较提示。不传 `--screenshots-dir` 时使用临时截图目录，并在输出中打印路径。不改动仓库中的示例 CSV。

排查本地或 CI 失败时，先确认使用已安装 `.[dev]` 的 Python 环境，并检查看板依赖及 Chromium 缓存。指定截图目录后，各阶段会保留 `browser-<phase>.stdout.log`、`browser-<phase>.stderr.log`，服务日志为 `studio-server.stdout.log` 和 `studio-server.stderr.log`。浏览器操作失败时会尝试保存 `model-version-compare-<phase>-failure.png`，其中 `<phase>` 为 `empty`、`insufficient`、`single` 或 `compare`。CI 的 dashboard job 会在结束后上传 `model-version-compare-screenshots` 产物，失败时也可从 Actions 运行中下载。

历史 Verify 运行 `50213870093` 的 dashboard 作业 `154864709145` 在步骤 `Run python scripts/smoke_model_version_compare.py --screenshots-dir "${TMPDIR}/model-version-compare-screenshots"` 失败，GitHub 步骤注解为 `Process completed with exit code 1.`。失败根因是当时 Python 入口把版本 ID 直接作为 Node 浏览器脚本第三个参数，而该参数要求 `empty`、`insufficient`、`single` 或 `compare` 阶段名，浏览器启动前因此触发参数断言。修复差异位于 `scripts/smoke_model_version_compare.py`：改为经 `run_browser_phase` 显式传入阶段名和阶段参数，并在 `scripts/smoke_model_version_compare_browser.mjs` 导航前注册版本列表响应监听；差异见 [根因修复提交](https://github.com/zhyzx35607/warehouse-modeling-agent/compare/f608b3817c101040b7286d46bb6ae40d5e737ae5...8b6d059)。

原始 Actions job 日志应从 [失败运行](https://github.com/zhyzx35607/warehouse-modeling-agent/actions/runs/50213870093) 下载；本地匿名 API 下载因 GitHub API 返回 `403 rate limit exceeded`，且 `gh auth status` 无可用登录凭据，未能取得原始日志压缩包。失败运行页面目前可核验步骤名和退出码，但它不是原始 stdout/stderr，不能替代原始日志。复验时完整运行以下命令，确认四个阶段均通过、生成十张截图（包含同版本提示），且页面错误、`console.error` 与 HTTP 5xx 均为零。[失败运行](https://github.com/zhyzx35607/warehouse-modeling-agent/actions/runs/50213870093) · [根因修复差异](https://github.com/zhyzx35607/warehouse-modeling-agent/compare/f608b3817c101040b7286d46bb6ae40d5e737ae5...8b6d059)

```bash
npm --prefix dashboard ci --ignore-scripts --include=optional
(cd dashboard && npx playwright install --with-deps chromium)
python scripts/smoke_model_version_compare.py --screenshots-dir "${TMPDIR:-/tmp}/model-version-compare-screenshots"
```

若 Chromium 已安装但 Linux 缺少共享库，可单独执行以下系统依赖安装命令后重试冒烟脚本：

```bash
(cd dashboard && npx playwright install-deps chromium)
```

启动本地看板后打开 <http://127.0.0.1:8000/studio>，完成至少两次编译，再选择两个版本执行比较。服务也提供以下接口，接口返回 JSON，`<id>` 是版本列表中的版本标识：

- `GET /api/demo/v2/model-versions` 获取版本列表。响应的 `versions` 数组包含 `id`、`created_at`、`table_count` 和 `field_count`。
- `GET /api/demo/v2/model-versions/<id>` 获取单个版本详情。响应包含 `version` 和完整的 `blueprint`。
- `POST /api/demo/v2/model-diff` 比较两个版本，请求体使用 `{"left_id":"版本一","right_id":"版本二"}`。响应包含左右版本元数据 `left`、`right`，以及按 `summary`、`tables`、`fields`、`field_contracts` 和 `relationships` 组织的 `diff`；CLI 输出则直接是这份 `diff`，没有版本元数据包装。
- `GET /api/demo/v2/model-diff/<left_id>/<right_id>.json` 下载与 POST 响应内容相同的差异报告 JSON，适合保存、审阅或接入其他校验流程。

例如，可在看板运行时使用以下命令列出版本、查看详情、比较并下载报告：

```bash
BASE_URL=http://127.0.0.1:8000
# 将下面两个示例值替换为版本列表返回的实际 ID
LEFT_ID="left-version-id"
RIGHT_ID="right-version-id"
curl "$BASE_URL/api/demo/v2/model-versions"
curl "$BASE_URL/api/demo/v2/model-versions/$LEFT_ID"
curl -X POST "$BASE_URL/api/demo/v2/model-diff" \
  -H 'Content-Type: application/json' \
  -d "{\"left_id\":\"$LEFT_ID\",\"right_id\":\"$RIGHT_ID\"}"
curl -o model-diff.json \
  "$BASE_URL/api/demo/v2/model-diff/$LEFT_ID/$RIGHT_ID.json"
```

在仓库根目录运行 `python scripts/smoke_model_version_compare.py --screenshots-dir docs/screenshots/model-version-compare` 可重放本任务浏览器验收并保留截图。验证使用本地看板和临时合成数据，不需要外部模型服务。

## 预览 Studio 模型 SQL

Studio 可针对审核后的模型蓝图预览单一 SQL 方言的编译结果，无需上传源数据。该操作只校验并生成 SQL，不会执行脚本、在 SQLite 落表或保存模型版本；需要实际编译并落表时，仍使用原有的“编译并执行 SQLite”流程。此功能生成的是数仓模型 DDL/DML，不是[dbt 模型查询结果预览](#编辑模型时预览-sql-结果)：后者会在当前工作区导入的 CSV 上执行只读查询。

打开 `http://127.0.0.1:8000/studio`，如需预览当前蓝图，先导入 CSV 或 SQLite 数据并点击“探查源数据”；也可以选择已保存版本。页面顶部的“单模型 SQL 预览”区域中选择蓝图来源、模型和 SQL 方言，再点击“预览 SQL（不执行）”。生成脚本后，可点击“复制 SQL”复制到剪贴板，或点击“下载 SQL”保存为 `.sql` 文件；生成预览前这两个按钮不可用。预览只生成脚本，不会执行 SQL、落表或创建模型版本。

若没有当前蓝图且没有已保存版本，预览区域会提示先导入并探查数据；所选蓝图没有模型时会提示没有可选模型。生成预览前会提示选择模型和方言并点击“预览 SQL（不执行）”。页面预览只请求 SQL 预览接口，不会调用“编译并执行 SQLite”流程。

保持本地看板运行，向 `POST /api/demo/v2/preview` 提交 `blueprint` 和 `dialect`。支持 `sqlite`、`postgresql`、`doris` 和 `duckdb`；响应中的 `sql` 是对应方言的脚本。

```bash
curl --fail --silent --show-error \
  -H 'Content-Type: application/json' \
  -d '{"blueprint":{"tables":[{"name":"ods_orders","layer":"ODS","source":"orders","columns":[{"name":"order_id","type":"integer","source_column":"order_id"}]}],"relationships":[]},"dialect":"postgresql"}' \
  http://127.0.0.1:8000/api/demo/v2/preview
```

需要探查数据、编译所有方言并在 SQLite 落表时，继续使用 `POST /api/demo/v2/compile` 或 Studio 的“编译并执行 SQLite”操作。

在仓库根目录运行 `python scripts/smoke_model_sql_preview.py`，可验证 Studio 页面和预览接口只生成所选模型的 SQL，并确认预览不会落表或保存模型版本。

## 预览 Studio 模型查询结果

先在 Studio 完成一次“编译并执行 SQLite”，生成已保存的模型版本。打开 `http://127.0.0.1:8000/studio`，在“模型查询结果预览”区域选择版本和模型，再点击“预览查询结果”。结果区会显示查询输出字段、样例行和结果行数；没有返回行或查询失败时，页面会显示相应状态。

运行 `python scripts/smoke_model_query_preview.py` 可通过 Studio 的真实应用入口检查已保存版本的模型查询、结果字段与行数，以及空结果和查询失败反馈。

## 导出模型血缘

关系图根据**审核后的模型蓝图**生成。模型表节点逐行显示表名与蓝图已声明的字段名，源表引用节点显示表名。实线表示 `tables[].source` 到下游模型的读取依赖。虚线表示 `relationships` 中引用表到被引用表的关联键，可包含复合键。导出接口以只读方式生成关系图。

通过以下看板或 API 步骤导出 Mermaid。字段字典 JSON、Markdown 和 SQLite 建表 SQL 由 `warehouse-model-export` 导出。Live 设计页面的“查看字段来源”展示 SQL 输出字段的来源。

### 从页面导出

1. 打开 `http://127.0.0.1:8000/studio`，选择 `examples/retail/` 下的 `customers.csv`、`products.csv`、`sales.csv`，点击“探查源数据”。
2. 展开“编辑蓝图 JSON”，审核模型表、字段及来源。将下面的对象加入顶层 `relationships` 数组，以声明销售与商品的关联键。

   ```json
   {
     "source_table": "dwd_sales",
     "source_columns": ["product_id"],
     "target_table": "dim_products",
     "target_columns": ["product_id"]
   }
   ```

3. 点击“编译并执行 SQLite”。“模型血缘导出”面板预览本次已编译蓝图的关系。
4. 点击“复制 Mermaid”或“下载 .mmd”。下载文件名为 `model-lineage.mmd`，保存位置由浏览器的下载设置决定。展开“查看 Mermaid 源码”也可手动保存。

### 用 API 保存到明确路径

保持服务运行，在另一终端进入仓库根目录并执行以下命令。命令用实际 CSV 探查并编译模型，再导出该蓝图。服务使用其他端口时，在此终端设置 `WAREHOUSE_BASE_URL`。

```bash
python3.12 - <<'PY'
import json
import os
from pathlib import Path
from urllib.request import Request, urlopen

base_url = os.environ.get("WAREHOUSE_BASE_URL", "http://127.0.0.1:8000").rstrip("/")

def post(action, payload):
    request = Request(
        f"{base_url}/api/demo/v2/{action}",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urlopen(request, timeout=60) as response:
        return json.load(response)

tables = {
    name: Path(f"examples/retail/{name}.csv").read_text(encoding="utf-8")
    for name in ("customers", "products", "sales")
}
blueprint = post("profile", {"tables": tables})["blueprint"]
blueprint.setdefault("relationships", []).append({
    "source_table": "dwd_sales",
    "source_columns": ["product_id"],
    "target_table": "dim_products",
    "target_columns": ["product_id"],
})
compiled = post("compile", {"tables": tables, "blueprint": blueprint})
result = post("model-lineage-export", {"blueprint": blueprint})

output = Path("artifacts")
output.mkdir(parents=True, exist_ok=True)
(output / "model-lineage.mmd").write_text(result["mermaid"], encoding="utf-8")
(output / "model-blueprint.json").write_text(
    json.dumps(blueprint, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
)
with urlopen(base_url + compiled["download"], timeout=60) as response:
    (output / "warehouse.sqlite").write_bytes(response.read())
print("产物目录：", output.resolve())
print(f"表节点：{result['table_count']}；关系：{result['relationship_count']}")
PY
```

输出为仓库根目录下的 `artifacts/model-lineage.mmd`、`artifacts/model-blueprint.json` 和实际编译的 `artifacts/warehouse.sqlite`；同名文件会被覆盖。可将 `.mmd` 的内容放入支持 Mermaid 的 Markdown 代码块中渲染。

此示例生成 11 个表节点（含 3 个源表）、8 条读取依赖和 1 条显式关联键关系。响应中的 `relationships` 列出这些边，`relationship_count` 为 `9`。`POST /api/demo/v2/model-lineage-export` 接收形如 `{"blueprint": ...}` 的请求体。

### 没有关系时

`relationships: []` 时，声明了 `source` 的模型表仍会生成读取依赖边。两类边均缺省时，`relationship_count` 为 `0`，已声明的表节点及字段仍可预览、复制和下载。

保持本地服务运行，用 `curl` 向导出接口提交一个只声明表和字段的蓝图。

```bash
base_url="${WAREHOUSE_BASE_URL:-http://127.0.0.1:8000}"
curl --fail --silent --show-error \
  -H 'Content-Type: application/json' \
  --data-binary @- "${base_url%/}/api/demo/v2/model-lineage-export" <<'JSON'
{"blueprint":{"tables":[{"name":"isolated_sales","layer":"ADS","columns":[{"name":"product_id"},{"name":"quantity"}]}],"relationships":[]}}
JSON
```

响应包含一张表、两个字段和零条边。

```json
{
  "mermaid": "flowchart LR\n  n0[\"isolated_sales<br/>product_id<br/>quantity\"]\n",
  "table_count": 1,
  "relationship_count": 0,
  "relationships": []
}
```

以上蓝图用于验证导出接口和独立挂载的“模型血缘导出”面板，面板会提示“当前模型暂无关系”，并提供复制和下载。Studio 中先按页面步骤编译满足字段和来源约束的蓝图，再导出关系图。首次编译完成后，面板的导出按钮才可用。

### 失败恢复

| 现象 | 恢复方式 |
|---|---|
| 页面返回 503，提示构建看板 | 缺少 `dashboard/dist/index.html`。重新执行安装步骤中的 npm 安装和构建命令，再刷新页面。 |
| npm 缺少平台相关的可选依赖 | 使用 `npm --prefix dashboard ci --ignore-scripts --include=optional` 按锁文件重新安装，再构建。 |
| 端口占用或 API 连不上 | 使用 `python -m warehouse_demo --serve --port 8001`，浏览器改用 `http://127.0.0.1:8001`，API 命令前设置 `export WAREHOUSE_BASE_URL=http://127.0.0.1:8001`。 |
| 编译报错或提示“下面显示上次编译的结果” | 修正蓝图 JSON 或点击“恢复推断蓝图”，再点击“编译并执行 SQLite”。 |
| 导出接口返回 HTTP 400 | 检查各模型表名是否唯一、关系两端的表和字段是否已声明、两侧字段列表是否等长。修正蓝图后重新编译。 |
| 请求失败或图形预览失败 | 请求失败可点“重新生成血缘”。Mermaid 渲染失败时可复制或下载源码。剪贴板失败时，展开“查看 Mermaid 源码”手动复制。 |

需要隔离数据排查时，停止服务后用新目录启动。

```bash
export TMPDIR="${TMPDIR:-/tmp}"
mkdir -p "$TMPDIR"
recovery_data="$(mktemp -d "$TMPDIR/warehouse-recovery-data.XXXXXX")" &&
WAREHOUSE_STUDIO_DATA="$recovery_data" python -m warehouse_demo --serve
```

### 定向验证与浏览器冒烟

在仓库根目录用[快速开始](#快速开始)准备的虚拟环境运行模型关系的定向测试。

```bash
export TMPDIR="${TMPDIR:-/tmp}"
mkdir -p "$TMPDIR"
. "$TMPDIR/warehouse-venv/bin/activate"
python -m pytest tests/test_model_lineage_export.py -q
```

浏览器冒烟使用快速开始构建的看板。已有与锁文件配套的 Playwright Chromium 时，沿用当前浏览器缓存位置和 `PLAYWRIGHT_BROWSERS_PATH` 设置，直接运行以下命令。

```bash
python scripts/smoke_model_lineage_export.py
```

全新环境缺少 Playwright Chromium 时，可按 CI 的命令首次安装。Linux 安装系统依赖可能需要管理员权限。后续运行沿用同一 `PLAYWRIGHT_BROWSERS_PATH`。

```bash
export TMPDIR="${TMPDIR:-/tmp}"
mkdir -p "$TMPDIR"
. "$TMPDIR/warehouse-venv/bin/activate"
export PLAYWRIGHT_BROWSERS_PATH="${PLAYWRIGHT_BROWSERS_PATH:-$TMPDIR/warehouse-playwright}"
(cd dashboard && npx playwright install --with-deps chromium)
python scripts/smoke_model_lineage_export.py
```

Linux 上若浏览器已缓存但启动时缺少系统库，可执行 `(cd dashboard && npx playwright install-deps chromium)` 后重试。冒烟脚本启动临时 HTTP 服务，用实际 CSV 验证编译、SVG 预览、复制、下载和无关系状态，并核对导出前后的模型版本与 SQLite 校验值。脚本结束时清理 `TMPDIR` 下为本次验证创建的临时目录。

## 在数据预览中查看字段画像

在仓库根目录构建并启动本地看板，需要 Python 3.11+ 和 Node.js 20+：

```bash
npm --prefix dashboard ci --ignore-scripts --include=optional
npm --prefix dashboard run build
python3 -m warehouse_demo --serve
```

打开 `http://127.0.0.1:8000/join-datasets`，在“业务数据表”中导入 UTF-8 CSV，再到“数据质量与清理”区域选择这张表。“字段画像总览”会逐字段显示推断类型、空值数与比例、唯一值数；可按字段名称搜索、按字段类型筛选，或只看有空值的字段。点击总览中的字段名可定位到原始预览列并打开详细画像，也可点击原始数据预览中的“查看画像”。详情面板会显示字段名、类型、总行数、非空数量及比例、空值数、唯一值数和最多 10 个常见值及其频次、占比。数值字段显示最小值、最大值和平均值，日期字段显示日期范围，文本字段显示长度范围、平均长度和常见长度。

点击“在筛选中使用此字段”会滚动到筛选编辑器，并预填字段和最常见值；没有非空常见值时会预填“不为空”条件。可继续调整条件并保存为筛选方案，之后预览匹配结果或下载完整结果 CSV。点击“在图表中使用此字段”会滚动到现有图表入口，将当前字段放入适用的分类或数值位置。日期字段可作为分类字段；数值字段会作为汇总字段，随后可在图表面板调整其他选项。

总览中的“下载 CSV”和“下载 Markdown”会导出当前数据表所有字段的画像概览，报告中的统计行保留原始字段名，便于回到对应字段核查。筛选条件只影响总览显示，不会删改或筛掉报告中的字段。报告包含推断类型、空值比例、唯一值数、常见取值，以及适用的数值范围或统计值。

运行 `python3 scripts/smoke_column_profile.py` 可通过本地看板导入含缺失值、重复值、分类字段、数值字段和日期字段的真实 CSV，在浏览器中查看画像、筛选字段、应用常见值筛选，并下载核对 CSV 与 Markdown 报告。看板构建和浏览器依赖准备方式见该命令对应的 GitHub Actions dashboard 检查。

## 统一字段取值

在关联数据表页（`/join-datasets`）导入 UTF-8 CSV，在“当前数据预览”中点击需要处理的字段名旁的“查看画像”，再在字段画像的“统一字段取值”区域操作。常见取值及行数会列在字段详情中。选择一个或多个原值，填写统一后的目标值并生成预览；预览会显示受影响行数及修改前后的记录。检查无误后确认应用，所选原值会替换为目标值，并写入当前数据处理结果。之后的数据预览、筛选、图表和 CSV 下载会使用处理后的结果。

例如，字段 `地区` 中的 `北京`、`北京市` 和 `Beijing` 可一起映射到 `北京`。仓库中的 `scripts/smoke_value_mapping.py` 使用真实 CSV 经应用入口完成导入、预览、确认和下载，并重新读取下载文件检查目标字段内容。

## 拆分与拼接字段

在 `/join-datasets` 导入 CSV 并于“数据质量与清理”中选择数据表后，可从“当前数据预览”的字段操作菜单拆分或拼接字段。操作会先展示实际样本预览；核对新字段名称、列顺序和空值结果后确认应用。生成的新字段保留在当前处理结果中，原字段不变；应用后可在现有数据预览和分析字段选择器中使用，也会随处理结果 CSV 下载。

拆分时指定分隔符、最多生成的列数和各新列名称。拆出的值少于设定列数时，缺少的位置补为空；值多于上限时，剩余部分按原分隔符归并到最后一列，便于保留未预期的规格内容。例如，最多拆成三列时：

| 原规格 | 材质 | 尺码 | 其他规格 |
|---|---|---|---|
| `棉麻，M，藏青，修身` | `棉麻` | `M` | `藏青，修身` |
| `羊毛，L` | `羊毛` | `L` | 空 |
| 空 | 空 | 空 | 空 |

上述示例使用中文逗号 `，` 作为分隔符。归并只影响超过拆分上限的尾部内容，不会静默丢弃它们。

拼接时选择两个或多个字段，可调整拼接顺序、设置连接文字，并决定是否跳过空值。比如按“姓”“名”的顺序拼接，连接文字设为空格并跳过空值，`林` 与 `小雨` 得到 `林 小雨`；姓为空、名为 `小雨` 时结果是 `小雨`，不会留下多余空格。关闭跳过空值时，空字段仍按设置的连接文字占位。姓名等源字段会保留，拼接结果写入新字段。

使用导入预览、字段操作、确认应用和 CSV 下载完整验证这两种操作，可运行 `python3 scripts/smoke_column_split_merge.py`。脚本会检查拆分后的列名与顺序、空值填充、超出上限的尾部归并、拼接空值处理以及原字段保留。

## 从数据表生成图表并下载 PNG

按[快速开始](#快速开始)安装依赖并启动看板。

打开 `http://127.0.0.1:8000/join-datasets`，在“业务数据表”中上传 UTF-8 CSV。在同一页的“数据质量与清理”中选择已导入的数据表，即可使用“数据表图表”面板；也可以从导航进入“数据透视与图表”（`/pivot-explorer`）并选择该表。选择分类字段、数值字段和柱状图或折线图，点击“生成图表”即可预览，再点击“下载 PNG”保存图片。图表使用整张导入表，按分类汇总数值字段并保持类别在原表中的首次出现顺序。图表下方还会显示汇总数据预览表，逐行列出分类及其数值合计，方便核对绘图结果。字段值变化后重新生成即可更新图表、汇总表和下载内容。

数值字段选择器只提供可识别为数值类型的字段。如果所选字段没有可绘制数字，页面会显示“字段“字段名”中没有可绘制的数值，请选择包含数字的字段”，例如字段名为 `Sales` 时会提示 `字段“Sales”中没有可绘制的数值，请选择包含数字的字段`。如果整张表没有可识别的数值字段，页面也会提示检查导入的字段类型；文本和日期字段不能作为数值字段。

可先上传仓库示例 [`examples/pivot-explorer/sales.csv`](examples/pivot-explorer/sales.csv)。分类字段选 `Region`、数值字段选 `Sales`，生成柱状图后应显示 `North` 为 440、`South` 为 380；分类字段改为 `Month` 并选择折线图，可查看 2025-01 的 380 和 2025-02 的 440。PNG 文件名包含数据表名和所选字段，图片标题也会标出字段名，便于核对图片与原表。

同一页面也可将数据透视成交叉汇总表：在“构建数据透视表”中选择行字段、可选的列字段、数值字段和汇总方式（求和、平均值或计数），点击“运行透视”。例如用示例 CSV 选择 `Region` 为行字段、`Month` 为列字段、`Sales` 为数值字段并按求和汇总，表格会显示 North 两个月分别为 200 和 240、行总计 440，South 分别为 180 和 200、行总计 380；底部列总计为 380 和 440，交叉汇总总计为 820。选择计数可统计记录数，无需选择数值字段。点击“下载 CSV”可导出当前交叉汇总结果及行、列和总计。字段选择和导出步骤见[透视表示例说明](examples/pivot-explorer/README.md)。运行 `python3 scripts/smoke-pivot-explorer.py` 可通过本地 HTTP 入口上传示例、生成透视表并核对 CSV 导出。

运行透视后，可在结果区查看本次查询 SQL，并复制或下载 SQL 文件。SQL 会按当前行字段、可选列字段、数值字段、汇总方式和筛选条件生成；更改透视配置后重新运行，SQL 与结果同步更新。计数按记录统计，不要求选择数值字段。若没有记录符合筛选条件，结果区会说明没有符合条件的数据；仍可查看、复制或下载对应 SQL，核对当前透视配置与筛选条件。

端到端冒烟会通过本地看板上传这份真实 CSV，在页面中生成上述柱状图和折线图、下载 PNG，并检查图片可打开且包含图表内容。按[定向验证与浏览器冒烟](#定向验证与浏览器冒烟)准备 Playwright Chromium，然后在仓库根目录运行以下命令。

```bash
python3 scripts/smoke_data_chart_export.py
```

## 按字段分组汇总并下载结果

在本地看板的“数据预览”中导入 UTF-8 CSV，打开“字段分组汇总”区域。选择一个分组字段、一个统计字段和聚合方式后，页面会立即显示分组记录数及统计值。聚合方式包括数量、求和、平均值、最大值和最小值；数量按记录计算，其他方式要求统计字段包含数字。空值会作为独立的“（空）”分组保留，无法转换为数字的统计字段会显示提示，不会悄悄生成错误结果。

结果可以切换表格或柱状图查看。点击“下载汇总 CSV”会导出分组字段和统计值，文件保留空值分组，便于在电子表格中继续核对。重新选择字段或聚合方式即可刷新预览，原始导入数据不会被修改。

仓库提供了可重复核对的真实样例 [`examples/group-summary/sales.csv`](examples/group-summary/sales.csv)，说明和手工计算见 [`examples/group-summary/README.md`](examples/group-summary/README.md)。例如按 `地区` 分组并对 `销售额` 求和时，华东、华南、华北和“（空）”四组分别为 300、350、200 和 120；选择平均值时分别为 100、175、100 和 60。选择“数量”时四组记录数分别为 3、2、2 和 2。将 `渠道` 选为统计字段并选择求和或平均值会得到非数字字段提示。

也可以使用命令行直接生成汇总 CSV，省略 `--output` 时结果写入终端；数量统计无需指定统计字段：

```bash
python3 -m warehouse_modeling_agent.group_summary examples/group-summary/sales.csv \
  --group 地区 --value 销售额 --aggregation 求和 --output 地区销售额.csv
python3 -m warehouse_modeling_agent.group_summary examples/group-summary/sales.csv \
  --group 地区 --aggregation 数量
python3 -m warehouse_modeling_agent.group_summary --help
```

命令支持重复指定或逗号分隔的多个分组字段。聚合方式可用“数量”“求和”“平均值”“最大值”“最小值”，也兼容 `count`、`sum`、`avg`、`max` 和 `min`。

启动看板后，下面的浏览器冒烟会导入真实样例，选择分组和统计字段，检查数量、求和、平均值、空值分组及非数字字段提示，在表格和柱状图间切换，并下载后逐行核对 CSV 内容。先构建并在一个终端启动服务：

```bash
npm --prefix dashboard ci --ignore-scripts --include=optional
npm --prefix dashboard run build
WAREHOUSE_STUDIO_DATA=/tmp/group-summary-demo python3 -m warehouse_demo --serve --host 127.0.0.1 --port 8765
```

再在另一个终端运行浏览器冒烟和相关测试：

```bash
node scripts/smoke_group_summary_browser.mjs http://127.0.0.1:8765 examples/group-summary/sales.csv /tmp/group-summary-download
pytest -q tests/test_group_summary.py tests/test_group_summary_http.py tests/test_pivot_explorer.py
```

## 字段说明书

首次使用时，在仓库根目录构建并启动本地看板：

```bash
npm --prefix dashboard ci --ignore-scripts --include=optional
npm --prefix dashboard run build
python3 -m warehouse_demo --serve
```

打开 `http://127.0.0.1:8000/join-datasets`，导入 UTF-8 CSV 并在原始数据预览标题旁点击“编辑字段说明”。也可从看板导航进入“字段说明书”（`/data-dictionary`）并选择已导入的数据表。页面按字段展示类型、空值数量与比例，以及最多三个不同的非空示例值。在“中文名”和“业务说明”列填写团队使用的名称与业务口径，然后点击“保存字段说明”。刷新页面或重新选择该表即可检查已保存内容。

点击“导出 CSV”或“导出 Markdown”可下载字段说明书，内容包括字段类型、空值数量与比例、示例值、中文名和业务说明；导出前会先保存当前编辑内容。字段说明与数据集一起保存在看板的数据目录中，默认目录为 `.demo-data/`，也可通过 `WAREHOUSE_STUDIO_DATA` 指定；刷新页面或重启服务后仍可继续维护和导出。生成 dbt 模型草稿时会沿用字段说明书中的业务说明，草稿中仍可编辑。

运行 `python3 scripts/smoke-data-dictionary.py` 可通过看板 HTTP 入口导入示例表、检查字段画像、保存并重新读取字段说明，再核对 CSV 与 Markdown 下载文件。该命令也由 GitHub Actions 的 dashboard 检查运行。

## 样例数据质量预览与清理

先按上方“字段说明书”一节启动本地看板，打开 `http://127.0.0.1:8000/join-datasets` 并上传 UTF-8 CSV。导入后，上传区下方的“样例数据质量与清理”区域会显示空值单元格数、整行重复数及可识别的格式异常，包含首尾空白和同列混合日期或值格式等情况。

清理规则默认都未勾选，可按需要组合应用。规则按去除文本首尾空白、归一化空值标记、删除含空值的行、删除重复行的顺序执行。空值标记包括空内容、仅含空白的内容以及 `NA`、`N/A`、`NULL`、`NONE`、`?`，识别时忽略大小写。去重会保留首次出现的记录。预览显示清理后的记录数和最多 100 行结果，下载提供完整的清理后 CSV。

原始 CSV 保留在已导入数据集中，可在同一页面继续查看原始表格或下载原始文件。清理操作生成独立预览和下载，数值和日期保留其导入格式，可结合格式异常提示核对。仓库示例文件位于 [`examples/sample-cleaning/quality_sample.csv`](examples/sample-cleaning/quality_sample.csv)。

运行 `python3 scripts/smoke_sample_cleaning.py` 可通过本地看板 HTTP 入口导入该示例，核对空值、重复行和格式异常统计，应用全部四项规则后检查 4 行清理结果、CSV 下载内容及原始数据仍可读取。该命令也在 GitHub Actions 的 dashboard 检查中运行。示例初始包含 8 行数据、2 个空值单元格和 1 行精确重复。全部规则应用后，删除 2 行含空值记录和 2 行重复记录，清理后的 CSV 保留 4 行。

## 保存和重复使用数据筛选方案

按“字段说明书”一节的命令启动看板，打开 `http://127.0.0.1:8000/join-datasets` 并导入 UTF-8 CSV。在“样例数据质量与清理”区域选择数据表，在“筛选方案”中按字段设置一条或多条条件。支持等于、不等于、包含、数值大小比较以及为空、不为空；多条条件同时满足时记录才会出现在结果中。输入方案名称后点击“保存为新方案”。

方案按数据表分别保存。刷新页面或重新打开同一数据表后，从“已保存方案”选择方案，再点击“应用方案”即可重新查看筛选结果。可以修改方案名称，也可以删除不再需要的方案。结果表最多展示 100 条真实匹配记录，同时标明完整匹配行数。点击“下载筛选结果 CSV”会导出全部匹配记录和原字段表头，空结果也会保留表头。方案文件保存在看板数据目录的 `query-presets/` 子目录中，默认数据目录为 `.demo-data/`，也可通过 `WAREHOUSE_STUDIO_DATA` 指定。

运行 `python3 scripts/smoke_query_presets.py` 可使用仓库中的真实订单 CSV，通过看板 HTTP 服务上传两个数据集、创建方案、重启服务后重新读取并应用方案，再核对结果预览与完整 CSV 导出内容；同时验证方案重命名、删除，以及另一数据集无法读取或操作该方案。

## 生成 dbt 模型草稿

在本地看板导入 CSV 后，打开“dbt 模型草稿”（`/dbt-scaffold`），选择已导入的数据表和要纳入模型的字段，确认字段类型，填写模型名称并选择主键候选。字段业务说明可沿用字段说明书中的说明，并可在生成前修改。页面会预览 SQL 模型和 `schema.yml`，其中保留选择字段的类型和说明，并为主键候选及基础数据质量检查提供测试建议。下载 ZIP 可将这两份草稿文件带入后续 dbt 编辑流程。

运行 `python3 scripts/smoke_dbt_scaffold.py` 可通过应用 HTTP 入口导入 CSV、生成并预览草稿，检查 SQL、YAML 和字段说明，再验证 ZIP 下载内容。

## 编辑模型时预览 SQL 结果

在看板的“关联预览”（`/join-datasets`）导入 [`examples/join-workbench/orders.csv`](examples/join-workbench/orders.csv) 后，打开“dbt 模型草稿”（`/dbt-scaffold`），选择 `orders` 数据表并生成草稿。编辑“SQL 模型”中的查询后，点击“运行 SQL 预览”即可在当前工作区样例数据上运行 SQL；结果区展示返回列、推断列类型和最多 100 行结果。例如，可将 SQL 改为以下查询，查看已付款订单：

```sql
select order_id, tenant_id, amount_cents
from {{ source('imported_data', 'orders') }}
where status = 'paid'
order by order_id
```

修改 SQL 后可重新运行，确认字段名和筛选结果符合预期。点击“下载结果 CSV”会下载同一条 SQL 查询的结果，包含相同列和最多 100 行；结果超过 100 行时，下载也只包含预览展示的前 100 行。SQL 中使用 `ORDER BY` 可让这批行的顺序明确。该 CSV 是查询结果，不是原始导入文件。模型草稿仍可按原流程下载包含 SQL 模型与 `schema.yml` 的 ZIP。运行 `python3 scripts/smoke_sql_preview.py` 可通过应用 HTTP 入口验证数据导入、模型预览、重跑和 ZIP 下载；运行 `python scripts/smoke_preview_csv_export.py` 会检查结果 CSV 与预览行列一致，并验证 100 行上限。

## 收入变化拆解

在 `/revenue-drivers` 上传收入 CSV，映射金额和期间列，选定两个期间与一个地区、产品或渠道维度。页面展示 CSV 预览、贡献瀑布图、排序表格，并可导出 CSV 或 HTML。各组贡献会与总变化对账，结果是期间变化的算术拆解，不构成因果解释。样例和浏览器/CLI 操作见[收入变化拆解操作指南](docs/revenue-drivers.md)。

## 库存补货计划

在 `/inventory-planner` 上传销售和库存 CSV，映射 SKU、日期、销量、现有库存及可选的在途数量、供应商、交期和包装规格。页面按 SKU 连接数据，展示日均销量、库存覆盖天数和逐项计算过程；建议量按「日均销量 ×（交期 + 目标覆盖天数）− 现有库存 − 在途库存」计算，再向上取整到包装规格。没有匹配销售历史的 SKU 会留空并提示复核，观察到零销量则显示零需求。可按供应商调整交期、编辑建议量并下载草稿工作表；下载不会提交采购订单。合成样例位于 `examples/inventory_planner/`。

## 客户分群

打开 `/customer-segments` 上传订单 CSV，映射客户 ID、订单 ID、订单日期和订单金额。设置分析日期，以及近期天数、频繁订单数和高价值金额阈值。看板显示客户级 RFM 指标、互斥分群数量、净金额贡献、可搜索的客户明细，以及所选分群的 CSV 下载。高价值要求三个 RFM 条件同时满足；流失客户优先归入 Lapsed，因此分群数量会与分析日期内的客户数对账。负金额会降低客户金额，用于表示退款。[合成订单样例](examples/customer_segments/README.md) 说明了净订单金额字段和退款列的处理方式。

运行 `python3 scripts/smoke-customer-segments.py` 会在需要时构建看板，通过本地 dashboard server 上传样例，并检查修改分析日期和金额阈值会改变导出的高价值客户。

## 转化漏斗分析

在 `/conversion-funnels` 上传用户事件 CSV，映射用户标识、事件名和事件时间列，按发生顺序配置 2 至 5 个漏斗步骤，并设置整体转化时间窗口。每位用户是一个统计单位，同一步骤的重复事件只计一次；用户需先完成首步，后续步骤按时间递进，且全部发生在首步开始的整体时限内。页面展示各步骤到达人数、相对上一步及首步的转化率、流失人数，并可点开人数查看对应用户。缺少用户、事件或时间字段的记录会被排除，并显示实际记录数。可选择一个分类列比较渠道等分组，下载汇总 CSV、逐用户逐步骤明细 CSV 和包含本次事件数据的 SQLite 汇总 SQL。

样例位于 `examples/conversion_funnels/events.csv`，包括重复访问和注册、逆序事件、超时付费、缺失事件字段，以及自然流量、广告和推荐渠道。按“访问 → 注册 → 付费”设置 24 小时窗口时，人数为 6、4、2；改为 72 小时后为 6、4、3；改为“注册 → 访问 → 付费”后为 5、1、1。执行 `python3 scripts/smoke_conversion_funnels.py` 会构建看板并通过本地 HTTP 服务检查预览、顺序和窗口变化、人数列表、三类导出及汇总结果一致性。样例字段与计算规则见[转化漏斗样例说明](examples/conversion_funnels/README.md)。

## 用户事件留存队列

在仓库根目录启动本地看板：

```bash
python -m warehouse_demo --serve
```

打开 `http://127.0.0.1:8000/cohort-explorer`，上传 UTF-8 事件 CSV，或先在“CSV 数据导入”中保存数据集，再从“已导入的 CSV 数据”读取。用样例 [`examples/retention_cohorts/activity.csv`](examples/retention_cohorts/activity.csv) 时，字段和事件值映射如下：

| 看板设置 | 样例字段或值 | 含义 |
|---|---|---|
| 用户标识字段 | `user_id` | 区分用户的稳定标识 |
| 事件时间字段 | `event_at` | 每条事件发生的日期或时间 |
| 事件类型字段 | `event` | 记录事件名称的列 |
| 新增用户事件 | `signup` | 定义用户首次进入队列的事件值 |
| 回访事件 | `open` | 用来统计后续回访的事件值 |
| 时区、队列粒度 | `UTC`；按日或按周 | 带偏移时间先换算到所选时区；周队列从周一开始 |

选择字段、两种不同的事件值、时区和日/周粒度后，点击“生成留存队列”。页面展示留存热力表和本次计算 SQL；可点击已观察单元格核对用户与来源行，并下载人数/留存率 CSV、计算说明或 SQL。

每位用户最早的 `signup` 时间决定其新增批次。队列规模是该批次去重用户数；每期回访人数是该批次中在新增之后至少发生一次 `open` 的去重用户数，同一用户的重复事件只计一次。当前尚未结束的观察期会标为“进行中”；尚未观察到的未来周期显示“尚未到期”，人数和留存率为空而不是按零计算。详细口径见[留存队列操作指南](docs/retention-cohorts.md)，样例轨迹、预期结果和核算方法见[留存队列样例说明](examples/retention_cohorts/README.md)。端到端上传、日/周计算与导出检查可运行 `python3 scripts/smoke-retention-cohorts.py`。

## 导入 CSV 与复现异常

看板点击“下载五表模板 ZIP”，或使用仓库内 `examples/ecommerce-csv/` 的五份合成样例。网页选择“导入 CSV”并一次选中五份文件，点击“导入并建模”。也可以执行：

```powershell
python -m warehouse_demo --input-dir examples/ecommerce-csv
python -S scripts/verify_lab.py
python -S -m warehouse_demo.evaluate
```

样例包含 2 笔订单，已支付订单明细为 10000 分、拆分支付为 6000 + 4000 分。将自己的副本 `payments.csv` 中 6000 改为 5900 再导入，工作台会展示 `paid_order_balance` 失败、订单差额 -100 分及受影响的 DWD/DWS/ADS；两次结果可以直接比较。不会自动修改支付数据来制造“通过”。

导入总大小最多 4 MiB，订单最多 10000 行、其他表各最多 50000 行；CSV 列顺序遵循模板，金额以整数分表示。源 CSV 由浏览器发送到本机服务，不发给模型。运行保存在 `.demo-data/`；默认仅监听 `127.0.0.1`，当前为单机应用。

SQLite 和原始 JSON 产物保存整数分。HTTP 中超过 JavaScript 安全整数范围的值使用十进制字符串，页面以 BigInt 格式化金额，避免大金额在浏览器丢失一分钱。读取新 CSV 期间禁用导入，旧文件不会被误提交。

## 三分钟运行

只需要 Python 3.11+。在项目根目录执行：

```powershell
python -m warehouse_demo
```

每次运行会在 `.demo-data/时间戳/` 新建 SQLite 数据库，并生成：

| 文件 | 内容 |
|---|---|
| `warehouse.sqlite` | 合成源数据与实际落表的 ODS、DIM、DWD、DWS、ADS |
| `schema.json` | 从 SQLite 元数据探查出的列、主键、外键、行数 |
| `model.json`、`warehouse.sql` | 结构化模型与实际执行的 SQL |
| `report.json`、`report.html` | 数据质量检查与每日销售结果 |
| `lineage.json`、`lineage.mmd` | 表级血缘 |

```powershell
python -m warehouse_demo --orders 300 --seed 42
python -S scripts/run_demo.py --orders 20
```

演示包含客户、商品、订单、订单明细和支付五张源表；订单含取消场景，成功订单使用拆分支付。实现先聚合明细和支付再关联，避免多对多连接造成金额翻倍。主键粒度、空值、外键、订单数和源目标金额都从数据库实际计算。校验失败返回非零退出码，已有数据库不会被覆盖。

## 终端查询模型下游影响

`warehouse-model-downstream-impact` 读取单个模型蓝图或模型目录，查询指定模型表的上游、直接下游和多级下游。它做的是单个输入模型集合内的表级依赖影响分析，独立于两版目录比较；不生成字段变更清单、不做字段级血缘、不执行 SQL，也不对运行结果或数据影响下结论。仓库根目录安装项目后即可使用正式命令：

需要 Python 3.11 及以上版本和 pip。除特别标注的替代用法外，以下命令均从仓库根目录执行；查询只读取 JSON 蓝图，不需要启动看板或数据库。

```bash
python -m pip install -e .
warehouse-model-downstream-impact examples/downstream_impact/blueprint.json dwd_orders
```

输入为目录时，命令只读取目录顶层、按文件名排序的 `*.json` 文件，并合并其中的模型定义；不会递归扫描子目录。每份 JSON 可以是带 `tables` 的蓝图、Studio 导出的 `blueprint` 包装对象，也可以是含 `name` 与 `columns`/`fields` 的单模型对象，和模型版本比较 CLI 使用相同的目录读取语义。模型标识使用 `name`；`source` 和 `depends_on` 只按模型定义中显式声明的元数据建立依赖，不会解析 SQL 内容来猜测血缘。模型定义中的 `path` 用于报告定位，缺少时回退到提供该定义的 JSON 文件；详细报告同时保留提供模型定义的来源 JSON，便于追溯。

也可通过 Python 模块入口运行同一 CLI：

```bash
python -m warehouse_demo.model_downstream_impact_cli examples/downstream_impact/blueprint.json dwd_orders --json
```

示例中的合成订单模型链路为 `ods_orders -> dwd_orders -> dws_orders -> ads_orders`。查询 `dwd_orders` 时，上游为 `ods_orders`，直接下游为 `dws_orders`，`ads_orders` 是距离为 2 的多级下游。默认输出中文清单。添加 `--json` 后，输出包含 `table`、`upstream`、`downstream` 和 `unresolved` 的 JSON 结果，依赖项带有到目标模型的距离。蓝图和更多查询示例见[模型下游影响示例](examples/downstream_impact/README.md)。

指定的模型表必须存在于蓝图中。查询 `missing_model` 时，命令以退出码 `2` 结束，并向标准错误输出 `错误：模型表不存在：missing_model`。

```bash
warehouse-model-downstream-impact examples/downstream_impact/blueprint.json missing_model --json
```

运行以下冒烟命令，可验证直接和多级下游、ODS 节点的三级下游、独立模型空结果，以及未知模型错误。脚本会先构建项目 wheel，再在临时虚拟环境安装 wheel 并调用正式命令入口，避免把源码构建后端问题误判为查询逻辑失败：

```bash
python3 scripts/smoke_warehouse_downstream_impact.py
```

### 目录输入与详细报告

`examples/downstream_impact/catalog` 是包含多个顶层模型 JSON 的目录示例。默认输出是面向人工阅读的中文详细清单；`--markdown` 选择 Markdown 格式，`--output FILE` 将当前格式写入指定文件，省略时写到标准输出。`--json` 仍保持旧版四个顶层键 `table`、`upstream`、`downstream` 和 `unresolved`，便于已有脚本继续消费；与 `--details` 一起使用时，才会增加目录来源、拓扑顺序、解释路径和直接依赖证据等详细信息。

在 `--json --details` 输出中，下游条目的 `path` 是从目标模型到该下游的依赖链（模型名列表），不是文件路径；`model_path` 是模型声明路径，来自输入定义的 `path`，未声明时回退为定义来源 JSON 的路径；`definition_path` 始终指向提供该模型定义的 JSON 文件。

以下命令从仓库根目录复制即跑。虚拟环境和报告都放在 `TMPDIR` 下，最后一条 `cat` 只是查看报告，不会覆盖目录输入：

```bash
python3 --version
IMPACT_DIR="$(mktemp -d "${TMPDIR:-/tmp}/warehouse-downstream-impact.XXXXXX")"
python3 -m venv "$IMPACT_DIR/venv"
. "$IMPACT_DIR/venv/bin/activate"
python -m pip install .

warehouse-model-downstream-impact \
  examples/downstream_impact/catalog dwd_orders
warehouse-model-downstream-impact \
  examples/downstream_impact/catalog dwd_orders \
  --markdown --output "$IMPACT_DIR/dwd-orders-impact.md"
cat "$IMPACT_DIR/dwd-orders-impact.md"
warehouse-model-downstream-impact \
  examples/downstream_impact/catalog dwd_orders \
  --json --details --output "$IMPACT_DIR/dwd-orders-impact.json"
python -m json.tool "$IMPACT_DIR/dwd-orders-impact.json"
```

对示例目录查询 `dwd_orders` 时，报告包含 4 个已知下游：直接下游是 `dws_daily`、`dws_region` 和 `ads_summary`，间接下游是 `ads_report`。拓扑复核顺序从目标模型开始，只排序目标和已知下游：`dwd_orders -> dws_daily -> dws_region -> ads_summary -> ads_report`；这是依据依赖关系排列，而不是把“距离”从小到大作为唯一排序规则。每个模型给出一条确定的最短解释路径，并列出该模型的全部直接依赖依据；报告不会为了展示而穷举所有可能路径。

目录示例还故意包含 `missing_calendar` 这个未解析引用。它表示当前元数据解析不完整，不能据此宣称没有影响；同理，孤立模型只能表述为“无已知下游”，当目录中的其他模型仍引用未知对象时，报告会保留相应提示。`cycle_a <-> cycle_b -> cycle_report` 用于说明循环依赖：循环成员及被循环阻塞的项目无法可靠地线性排序，报告会标记这一限制，而不会伪造确定的拓扑顺序。

## 终端生成模型上游运行清单

`warehouse-model-upstream-run-list` 读取模型目录，为指定目标模型生成最小上游闭包及拓扑运行顺序。清单仅包含目标及其传递上游依赖，不纳入目录中的无关模型；同时说明依赖该模型的直接原因，便于复核为何需要纳入运行。它与 `warehouse-model-downstream-impact` 的下游影响查询不同：本命令面向运行前置关系和上游顺序，不分析目标变更会影响哪些下游模型。

命令只读取本地 JSON 模型定义并在内存中分析，不启动 Studio 或数据库、不执行 SQL，也不修改输入。目录输入只读取目录顶层的 JSON 模型定义；模型间依赖依据显式声明的依赖元数据，不从 SQL 文本推断。

在仓库根目录安装项目后，可传入模型目录和目标模型名：

```bash
python -m pip install -e .
warehouse-model-upstream-run-list examples/upstream_run_list/catalog ads_report
```

清单按上游先于下游的拓扑顺序排列，目标模型位于其依赖之后。未在输入目录中定义的 ODS 或其他源表会作为外部前置条件说明，不会被伪装成可运行的模型；若依赖图包含循环，报告会标记相关循环及无法可靠线性排序的模型，而不伪造执行顺序。

可将 Markdown 清单写入文件并检查结果：

```bash
UPSTREAM_DIR="$(mktemp -d "${TMPDIR:-/tmp}/warehouse-upstream-run-list.XXXXXX")"
warehouse-model-upstream-run-list \
  examples/upstream_run_list/catalog ads_report \
  --markdown --output "$UPSTREAM_DIR/ads-report-run-list.md"
cat "$UPSTREAM_DIR/ads-report-run-list.md"
```

运行冒烟命令可验证模型闭包、拓扑顺序、依赖原因、外部 ODS 前置条件和循环依赖处理：

```bash
python3 scripts/smoke_warehouse_upstream_run_list.py
```

## 终端扫描无下游模型候选

`warehouse-model-unused-models` 接收包含 `tables` 的蓝图 JSON 文件或目录，按当前蓝图 `tables[].source` 中的模型依赖查找零下游模型。该扫描不把外部 ODS 源或 `relationships` 作为模型依赖判据；输出只是待人工复核的清理候选，命令仅读取输入，不会删除或修改模型。

在仓库根目录安装项目后，可传入目录或单个 JSON 文件。默认在终端打印中文清理清单；`--output PATH` 将清单写入指定文件，`--json` 改为 JSON 格式：

```bash
python -m pip install -e .
UNUSED_MODELS_DIR="$(mktemp -d "${TMPDIR:-/tmp}/warehouse-model-unused-models.XXXXXX")"
warehouse-model-unused-models examples/unused_models
warehouse-model-unused-models examples/unused_models/04_ads_customer_monthly.json \
  --output "$UNUSED_MODELS_DIR/unused-models.txt"
warehouse-model-unused-models examples/unused_models --json
```

示例目录中的 `04_ads_customer_monthly` 和 `05_ads_customer_retention` 是候选模型；目录扫描只读取顶层 JSON 并按文件名排序合并。清单中的路径优先取表对象的 `path` 字段；若示例没有提供该字段，则使用包含模型定义的蓝图 JSON 文件路径。上游依赖会列出模型名称和距离，未解析的来源会单独列出，便于人工核对。

## 终端字段级模型血缘

`warehouse-column-lineage` 从本地模型蓝图追踪一个模型字段的上游来源或下游影响。它只读取 JSON 并在内存中分析，不启动看板、不连接数据库，也不执行 SQL。首次使用前，在仓库根目录安装项目命令：

```bash
python -m pip install -e .
```

仓库提供了从 ODS 订单金额、DWD 明细金额、DWS 按日汇总到 ADS 报表收入的合成样例。查询 ADS 字段的完整上游路径：

```bash
warehouse-column-lineage --models examples/column_lineage --model ads_orders --field revenue --direction upstream
```

反向查询 ODS 金额影响到的下游字段：

```bash
warehouse-column-lineage --models examples/column_lineage --model ods_orders --field amount --direction downstream
```

输入蓝图采用常见的 `tables` 格式：每个表含 `name`、可选的 `layer` 与 `source`，以及 `columns`；字段可通过 `source_column` 指向其来源字段，并用 `expression` 记录拷贝或聚合表达式。样例及字段映射说明见[字段级血缘 CLI 样例](examples/column_lineage/README.md)。使用自己的蓝图时，将 `--models`、`--model` 和 `--field` 换成相应路径、模型名与字段名。

## 字段变更影响查询

字段影响查询 CLI 根据输入的字段血缘图，列出字段变更会影响到的下游模型和报表。仓库根目录已有可运行的示例：

```bash
python -m src.lineage_impact.cli examples/lineage-impact/schema-change.json
```

看板中也可在 `http://127.0.0.1:8000/studio` 的“字段级血缘与变更影响”面板操作。先编译模型以保存版本，再选择模型版本、模型表、字段和变更类型；选择重命名或修改字段类型时，还需填写新字段名或新字段类型，最后点击“查询变更影响”。结果按受影响模型分组，展示字段位置、计算公式和依赖路径。此查询仅读取所选版本并在内存中分析字段血缘，不执行 SQL，也不修改模型或数据。

输入 JSON 包含 `nodes`、`edges` 和 `changes` 数组，可选 `max_depth`（默认 `64`，不能为负数）。`nodes` 中每个节点包含唯一的 `id`、`kind` 和 `name`；`kind` 可取 `source_field`、`transformation`、`output` 或 `report`。源字段还需提供 `data_type`，输出和报表节点需提供 `asset`，其 `name` 为资产名称，可用 `kind` 指定资产类型。`edges` 是 `[上游节点 id, 下游节点 id]` 二元数组。

每项变更使用 `field_id` 指向源字段，`kind` 可取 `removed`、`renamed` 或 `type_incompatible`。重命名变更需提供 `new_name`，不兼容类型变更需提供 `new_type`；`old_name` 和 `old_type` 可选。可参考[完整 JSON 示例](examples/lineage-impact/schema-change.json)，也可通过标准输入传入 JSON，将命令的文件参数省略。

结果的 `impacted_assets` 数组逐项列出受影响资产，包括名称和类型、变更类型、严重级别、节点 ID 组成的依赖路径及解释。字段删除的严重级别为 `critical`，重命名和不兼容类型变更为 `high`。示例中的 `amount` 从 `decimal` 改为 `string`，会影响 `daily_revenue` 模型和 `finance_report` 报表。

## Studio 字段级模型血缘

在 `/studio` 完成模型编译后，打开“字段级血缘与变更影响”面板并点击血缘图中的字段，可查看上游来源模型、字段和原始公式或表达式，以及下游影响。也可在“已保存模型依赖详情”中选择一个已保存版本和模型，在“字段说明书”对应字段行点击“查看血缘”；Studio 会从所选版本快照加载该字段的血缘，而不是改用当前蓝图。对已解析来源，点击“在图中查看此来源”可跳转并选中来源字段；若来源不在当前图中，Studio 会尝试定位唯一包含该字段的已保存版本。

字段详情会分别列出完整上游和下游路径。对每个可达的上游起点和下游终点，各展示一条最短完整路径，不枚举所有分支路径；点击“复制路径”可复制所选字段路径，若浏览器剪贴板不可用，路径仍会显示并提示手动复制。没有完整终点的环路或路径会显示说明性空状态。查询变更影响时，结果按模型分组列出字段位置、公式和从变更字段到受影响字段的依赖路径，供复核。

无法确认的字段来源会单独标为“未解析来源”，并显示原始引用或表达式及未解析原因；这类引用不会伪装成已确认的模型字段关系，也不会作为已解析的路径节点。编译响应和已保存模型版本详情均提供 `lineage` 与 `unresolved_lineage`；版本详情接口为 `GET /api/demo/v2/model-versions/<id>`。

字段选择（包括从已保存快照打开血缘）、来源跳转、影响查询和路径复制只读取当前编译结果或已保存版本并在内存中分析，不执行 SQL、不修改模型或数据，也不会创建模型版本。首次使用前如需生成已保存版本快照，仍须单独执行“编译并执行 SQLite”。

在仓库根目录运行以下浏览器冒烟，可验证已解析来源公式、最短完整路径与复制、未解析的 `COUNT` 来源说明、跨模型来源字段跳转、已保存版本影响查询及只读行为。需先按“快速开始”安装看板依赖，并确保 Playwright Chromium 可用；脚本使用临时数据目录，要求看板已构建：

```bash
npm --prefix dashboard run build
python3 scripts/smoke_model_lineage.py
```

脚本通过 Chromium 运行真实 Studio 页面，使用 `examples/retail/` 中的 CSV 和临时看板数据目录；运行结束时核对源 CSV、临时持久化数据及模型版本未因血缘查看而改变。

## Studio 模型详情与依赖影响

先安装 Python 和看板依赖，再在仓库根目录构建并启动 Studio。依赖安装步骤见[快速开始](#快速开始)。

```bash
npm --prefix dashboard run build
python -m warehouse_demo --serve
```

1. 打开 <http://127.0.0.1:8000/studio>。在“导入并探查”中选择 `examples/retail/` 下的 `customers.csv`、`products.csv` 和 `sales.csv`，点击“探查源数据”。
2. 在“审核 ER 关系与建模蓝图”下的“模型依赖关系”中选择模型，查看当前可编辑蓝图的“模型依赖图”。
3. 点击“编译并执行 SQLite”保存模型版本。在“已保存模型依赖详情”中选择该版本，再从模型列表点击 `dwd_sales`，查看所选版本快照中的依赖图。

也可以在“已保存模型查询结果预览”中选择版本和模型，点击“查看所选模型依赖”打开对应详情。

依赖图将所选模型突出显示在中间，上游在左侧，下游在右侧，并按与所选模型之间经过的依赖边数分列。模型定义中的 `source` 指定读取来源，可以是源数据表或另一个模型。图中的箭头从被读取的模型指向读取它的模型。以 `dwd_sales` 为例，`ods_sales` 是直接上游，`dws_sales` 是直接下游，`ads_sales` 通过 `dws_sales` 间接依赖 `dwd_sales`。

点击上游或下游模型节点即可查看该模型的依赖图和详情。孤立模型的图中只显示所选模型，并提示“此模型没有上游或下游模型依赖，是一个孤立模型。”

若来源未匹配到当前蓝图或已保存版本中的模型，详情会列出该来源，并说明它可能是外部源表，也可能是缺失的模型引用；这类来源无法继续展开，不会误标为孤立模型。

### 预览与导出模型依赖 Mermaid 图

在当前蓝图或已保存版本的“模型依赖图”中选定模型后，可预览对应 Mermaid 图，点击“复制 Mermaid”或“下载 .mmd”导出源码。箭头方向与依赖图一致，从上游来源指向读取它的下游模型。例如选中 `dwd_sales` 时，零售模型链路为 `ods_sales --> dwd_sales --> dws_sales --> ads_sales`，其中 `ods_sales` 在上游，`dws_sales` 和 `ads_sales` 在下游。无上下游依赖的模型仍显示为单独节点；循环依赖会保留循环边并对节点去重；缺失来源会作为未解析引用提示，不会误作已确认的模型依赖边。

运行 `python scripts/smoke_model_lineage_export.py` 可验证 Mermaid 图预览、复制和下载等导出行为。原有依赖图、箭头方向、孤立模型和模型节点跳转可另运行 `python scripts/smoke_model_dependency_map.py` 验证。

在同页的“已保存模型依赖详情”中选择已保存版本，再从模型列表打开模型，可查看该版本的字段名、类型和已有字段说明；未标注类型显示为“未标注”，缺少字段说明时会提示“暂无字段说明（请补充）”。点击“下载 Markdown”可导出包含模型版本、层级、来源和字段表的说明书，文件名包含模型名与版本号。此说明书读取所选已保存版本中的模型定义；与前文“字段说明书”一节中基于已导入 CSV、可编辑并保存的字段说明不同。

使用时，先在 `/studio` 导入并探查源 CSV，在蓝图中确认模型字段说明，再点击“编译并执行 SQLite”生成已保存版本。随后到“已保存模型依赖详情”选择该版本，从模型列表打开目标模型，即可读取该版本中的字段名、类型和说明，并可下载 Markdown。首次启动前按[快速开始](#快速开始)安装 Python 与看板依赖；手动启动命令如下：

```bash
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install -e '.[dev]'
(
  cd dashboard
  npm ci --ignore-scripts --include=optional
  NODE_OPTIONS=--max-old-space-size=2048 npm run build
)
python -m warehouse_demo --serve --host 127.0.0.1 --port 8000
```

打开 `http://127.0.0.1:8000/studio`，按上面的步骤导入、探查、编译并选择版本与模型。停止服务按 `Ctrl+C`。手动访问页面不需要安装 Playwright 浏览器；执行下面的浏览器冒烟前，应复用已有 Chromium，保留当前 `PLAYWRIGHT_BROWSERS_PATH`（未设置时使用 Playwright 默认缓存），先确认可执行文件存在。**本轮恢复环境禁止下载浏览器**；若检查失败，应指向已准备好的浏览器缓存后重试，不要运行浏览器安装命令。

```bash
browser_executable="$(cd dashboard && node -e 'console.log(require("playwright").chromium.executablePath())')"
test -x "$browser_executable" || {
  printf '找不到现有 Playwright Chromium：%s\n' "$browser_executable" >&2
  exit 1
}
printf '复用 Playwright Chromium：%s\n' "$browser_executable"
```

仅对**首次安装、没有浏览器缓存且允许下载的新环境**，可单独执行 `(cd dashboard && npx playwright install --with-deps chromium)`，然后重新检查；这不是本轮恢复或已有缓存环境需要执行的步骤。

在已激活虚拟环境的另一终端（或停止手动启动的服务后），从仓库根目录执行以下 Bash 命令复验。四个冒烟必须串行执行，不要添加 `&` 或并行测试参数；与 CI 相同，先完成模型血缘、血缘导出和依赖地图，再运行数据字典：

```bash
set -euo pipefail
export TMPDIR="${TMPDIR:-/tmp}"
mkdir -p "$TMPDIR"
{
  date -u '+串行复验开始：%Y-%m-%dT%H:%M:%SZ'
  python scripts/smoke_model_lineage.py
  python scripts/smoke_model_lineage_export.py
  python scripts/smoke_model_dependency_map.py
  python scripts/smoke_model_data_dictionary.py --artifacts-dir "${TMPDIR}/model-data-dictionary-artifacts"
  date -u '+串行复验完成：%Y-%m-%dT%H:%M:%SZ'
} 2>&1 | tee "$TMPDIR/model-data-dictionary-serial.log"
```

脚本启动真实本地 Studio 服务，以临时 CSV 和独立的 `WAREHOUSE_STUDIO_DATA` 建立 `ods_orders` 已保存模型，真实浏览器选择版本和模型，再核对全部字段名、类型、说明、缺失说明提示、每字段血缘入口及完整 Markdown 下载；不会读取或修改项目数据目录。冒烟复用上述已确认可执行的 Chromium，无需手动另起服务。`--help` 显示简体中文选项说明。

证据保存在 `$TMPDIR/model-data-dictionary-artifacts/`：`model-data-dictionary.png` 为字段截图，`model-data-dictionary-selection.png` 包含版本和模型选择上下文，`model-data-dictionary-verification.json` 逐字段记录期望值与实际值，另保留下载的 Markdown、`browser.stdout.log`、`browser.stderr.log` 和 `studio-server.log`。`cleanup.json` 记录服务退出码、浏览器退出码和临时目录删除结果，浏览器失败或超时也写出清理结果并保留原始异常。截图无效、内容不匹配、页面/API 报错均使命令失败；成功时要求临时服务已停止、临时数据已删除且浏览器退出码为零。完整差异核查、历史失败证据的可用性和本轮实跑结果见[模型数据字典恢复记录](docs/ci-recovery/model-data-dictionary-recovery.md)。

在“已保存模型依赖详情”中选择版本，再从模型列表打开模型；在 SQL 预览区域选择方言并点击“预览 SQL（不执行）”。生成的脚本可点击“复制 SQL”复制，或点击“下载 SQL”保存为包含模型名、版本号和方言的 `.sql` 文件。生成预览前会提示选择方言并点击预览；服务器未返回 SQL 时会说明该模型没有可用 SQL，请求失败时会显示错误信息。预览不会执行 SQL、落表、修改模型或创建版本。运行 `python scripts/smoke_model_sql_preview.py` 可启动隔离的本地 Studio，验证模型详情中的 SQL 展示、复制和下载。

在“已保存模型依赖详情”中选择版本并打开模型后，可在“模型测试结果”区域查看该版本中该模型关联的测试名称、状态、失败说明和执行时间；没有记录时会显示“此模型暂无测试结果”。此处只读取服务端为所选模型版本返回的结果，不会触发或自动执行测试；尚未写入或未关联到所选模型版本的结果不会显示。

外部测试运行器可将结果写入所选已保存版本中的模型，模型名需进行 URL 编码：

```http
POST /api/demo/v2/model-versions/{version_id}/models/{model_name}/test-results
Content-Type: application/json

{
  "test_results": [
    {
      "name": "not_null_id",
      "status": "failed",
      "failure_reason": "发现 1 条记录的 id 为空",
      "executed_at": "2026-12-17T12:00:00Z"
    }
  ]
}
```

每条记录需提供 `name` 和 `status`（`passed` 或 `failed`）；`failure_reason` 和 `executed_at` 可为字符串或 `null`。每次提交会替换该模型在该版本下的结果列表，作为调用方提供的最新快照保存；服务端不会运行测试，也不会核验结果是否属实。普通模型运行报告不会自动导入此处。

使用已安装的依赖和已构建的看板，在仓库根目录运行浏览器冒烟。脚本复用 Playwright 默认浏览器缓存中的 Chromium。若浏览器缓存位于自定义目录，请通过 `PLAYWRIGHT_BROWSERS_PATH` 指定该目录。

```bash
python3 scripts/smoke_model_dependency_map.py
```

字段级血缘的浏览器冒烟见上一节；`smoke_model_dependency_map.py` 验证草稿和已保存版本中的依赖地图及节点跳转。

## 导出模型运行结果为 Excel

首次使用时，在仓库根目录构建并启动看板（Python 环境与依赖按“快速开始”一节准备）：

```bash
npm --prefix dashboard ci --ignore-scripts --include=optional
npm --prefix dashboard run build
python3 -m warehouse_demo --serve
```

打开 `http://127.0.0.1:8000/demo`，可直接运行默认离线演示（120 笔订单、种子 7），也可选择“导入 CSV”并导入五表电商数据。快速验证 CSV 导入时可用 `examples/ecommerce-csv/` 中的合成样例；如使用自有数据，先准备符合五表模板的脱敏副本。离线演示及此处的 CSV 建模在本机运行，不调用模型服务。

结果页的“导出 Excel 工作簿”区可选择一个或多个源数据表及已落表模型，点击“下载所选结果”即可下载以运行编号命名的 `.xlsx` 工作簿。每个所选结果集各占一个工作表，工作表以数据表或模型名称命名；首行保留列标题并附带数据类型批注，后续行包含所选表的完整运行结果（不只限于页面预览行）。可一次导出多张表，便于在 Excel 中筛选、查看和继续分析。

## 从相关 CSV 预览星型模型

对一组 UTF-8 CSV 运行独立的本地建模流程。它会展示字段画像、候选事实粒度、键、度量、维度和关系警告；确认后执行生成的 DuckDB SQL，并把可查询数据库、SQL、关系图和 README 一起写入输出目录：

```bash
python -m warehouse_modeling_agent.csv_star_schema examples/retail --out warehouse-preview/
```

默认选择目录中的全部 CSV，也可以用 `--tables sales,products,customers` 选择子集；使用 `--yes` 可在脚本中明确批准提案。关系只会基于列名完全匹配且在目标文件中观察到唯一的候选键，模糊匹配会显示警告而不会建立关系。零售样例包含 6 条销售记录，预览查询覆盖按月份和品类销售额、区域销售额及商品销售额。

建模前，CLI 会逐个 CSV 打印数据质量摘要，检查缺失值、整行重复、同一列中的类型不一致和可疑标识符，并附上受影响列与示例数据行。使用 `--findings-out warehouse-quality.json` 保存机器可读的发现；加上 `--quality-only` 可只生成报告而不建模。报告不会修改源文件。

离线演示工作台的输出目录必须是新目录或现有空目录，拒绝目录自身的符号链接。数据库、JSON、SQL 和 HTML 均以独占方式创建，已有同名产物不会被覆盖；HTTP 仅接受合法整数参数，非法输入不会创建输出目录。

## Vue 看板

首次构建需要 Node.js 20+ 和网络，之后运行演示不需要联网：

```powershell
cd dashboard
npm ci --ignore-scripts --include=optional
npm run build
cd ..
python -m warehouse_demo --serve
```

打开 `http://127.0.0.1:8000/demo`，选择订单数和种子，运行后查看模型、检查、每日销售和血缘。服务仅监听本机。开发时可以运行 `npm run dev`，Vite 会将 API 代理到本地 8000 端口。

查看模型字段质量概览时，先在 `/demo` 运行离线演示；结果出现后，可在“分层模型”中点击目标模型的“查看数据与字段质量”，或切换到“数据预览”并从数据表选择器中选择一个已落表模型。只读数据预览下方会按字段展示空值率、唯一值数量和示例值；切换所选模型可查看相应模型的字段概览。使用仓库内的本地样例运行冒烟检查：

```bash
python scripts/smoke_column_quality_profile.py
```

## Demo 与 Live 的边界

| | 离线演示 | Live 工作流 |
|---|---|---|
| 入口 | `python -m warehouse_demo` | `python run.py` |
| 规划 | 明确标注的确定性电商规则 | LangGraph + 真实模型调用 |
| 数据 | 新生成的 SQLite 合成数据 | 用户自行配置的源数据库 |
| SQL | SQLite，实际执行 | Doris，包含编译与校验 |
| 状态和知识 | 本地 JSON / SQLite | PostgreSQL、可选 Neo4j / embedding |
| 执行 | 本机同步落表 | 可配置 DolphinScheduler |

离线演示不是 LLM 效果评测，也不模拟远程部署成功。Live 模式不会自动进入演示。ODS/DIM/DWD 的模型故障默认向上抛出；DWS/ADS 保留已有的重试、校验和失败状态。所有分层设计节点在严格模式下重试耗尽或熔断时都会报错，由任务运行器记录失败，不能被通用恢复包装器跳过。可选的旧版程序回退只有显式设置 `LLM_ALLOW_PROGRAMMATIC_FALLBACK=true` 才启用，并写入 warning。

## 配置 Live

```powershell
$venvPath = Join-Path $env:TEMP "venv"
python -m venv $venvPath
& "$venvPath\Scripts\python.exe" -m pip install -e .\vendor\cli-anything-dolphinscheduler
& "$venvPath\Scripts\python.exe" -m pip install -e ".[live,dev]"
Copy-Item .env.example .env
```

按自己的环境填写 `.env`：PostgreSQL 保存状态和注册表，Doris 作为目标数仓，DolphinScheduler 用于调度。仅看离线演示不需要这些服务。SM4 密钥由用户生成；仓库不提供生产凭据。PostgreSQL DSN 的 TLS 参数保持用户配置，不强制关闭 SSL。

支持 OpenAI 兼容端点（`custom` / `openai` / `deepseek`）和 Ollama；后者另装 `pip install -e ".[ollama]"`。模型提供商、模型名、上下文和输出上限须与实际服务一致。embedding 使用独立的 `LLM_EMBEDDING_API_BASE` / `LLM_EMBEDDING_API_KEY`，未配置时明确跳过语义补充；它不会误用聊天服务的地址。

```powershell
& "$venvPath\Scripts\python.exe" run.py
```

Live 工作台位于 `/live`，原有任务监控、人工澄清、审批、设计方案、报告、资产目录和指标库页面均保留。数据库变更和部署流程需要用户自行连接外部服务；本次验证均基于本地合成数据，未连接外部生产数据库或调度服务。

### 建模 SQL 字段来源追溯

在 Live 工作台的“任务”列表打开一个已有建模方案，进入“设计方案”页面（`/task/{任务编号}/design`）。每段模型 SQL 旁的“查看字段来源”会列出 SQL 输出字段及解析到的上游表和字段；点击来源可跳转到对应模型 SQL，方便从结果字段回查上游模型。来源关系由模型 SQL 自动解析生成；暂不支持识别的表达式会保留在模型 SQL 中，但不会伪装成已确认的字段映射。

## 保留的工程能力

- `wren_agent/graph.py`：建模状态机，浅层/深层探索、澄清、漂移检测、分层设计、校验修订、审批、部署、质量与报告。
- `wren_agent/compiler/`：语义设计到 Doris DDL/DML 的确定性编译、标识符/类型/源表约束。
- `wren_agent/tools/`：只读数据库探查、字段采样、LLM/embedding 接口、注册表、血缘、重试与调度适配器。
- `wren_agent/skills/`：11 份领域提示与校验规则；`eval/` 保留评估器和合成回归样例。
- `dashboard/`：Vue 3 界面；`warehouse_demo/` 是独立的标准库演示执行器。

来源改造修复了旧副本中 `@property` 被误替换、重复映射键、大小写/长度回归样例失真、评估输入缺失及 npm 完整性哈希被改写的问题。具体来源和许可范围见 [NOTICE.md](NOTICE.md)。

## 验证

```bash
python -S scripts/verify_demo.py
python -S scripts/verify_lab.py
python -S -m warehouse_demo.evaluate
python -m pytest tests -q
python scripts/smoke_preview_csv_export.py
cd dashboard
npm ci --ignore-scripts --include=optional
npm run build
node --test tests/*.test.mjs
python3 ../scripts/smoke_join_preview.py
python3 ../scripts/smoke_dbt_scaffold.py
python3 ../scripts/smoke-retention-cohorts.py
```

持续集成的完整命令及 Python 编译、SCD2 验证、其他 HTTP 冒烟和 Docker 检查见 [`.github/workflows/verify.yml`](.github/workflows/verify.yml)；上面的本地命令与工作流中的演示、看板构建和留存冒烟检查一致。测试使用本地占位配置和模拟适配器。离线验证还会故意篡改汇总金额，确认质量检查能够发现失败。

历史验证记录包含 815 项 Python、5 项 JavaScript 测试，以及离线演示的 10 个模型、26 项质量检查和 Vue 生产构建；这些数量不代表当前提交已验证。范围、依赖版本与未验证项见 [验证记录](docs/verification.md)。[简历与面试演示](docs/resume.md) 包含项目描述、架构图与三分钟演示步骤。

[英文版说明](README.en.md)

## 相关项目

- [Warehouse Modeling Agent](https://github.com/zhyzx35607/warehouse-modeling-agent) — LangGraph 数仓分层建模、SQL 编译校验与本地 CSV 实验室
- [Knowledge Navigator Agent](https://github.com/zhyzx35607/knowledge-navigator-agent) — 有界搜索/阅读工具、SQLite FTS5 + 混合召回与实时过期引用核验
- [Report Workbench Agent](https://github.com/zhyzx35607/report-workbench-agent) — 确定性 CSV 统计/图表、多模板批次队列、SSE 进度与可追溯报告导出
- [TraceForge](https://github.com/zhyzx35607/TraceForge) — 证据驱动的代码故障调查、SHA-256 审批绑定补丁与隔离回归验证工作台
