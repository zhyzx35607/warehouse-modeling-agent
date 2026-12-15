# 模型版本比较：第三轮验收记录

执行日期：2026-12-15。所有数据均为仓库合成零售数据或脚本内合成 CSV；服务只监听本机回环地址。前置自动化审计与本任务 Studio 浏览器实跑分开记录，不以其他功能的日志代替本任务证据。

## 前置审计

先核对已落地的前置功能 #20（版本差异接口）和 #22（Mermaid 关系导出）；它们的既有专用命令、断言与结果如下。它们只证明前置能力，不作为本任务 Studio 比较冒烟的证据。

### #20 并排查看两版数据模型的变更

执行命令（仓库根目录）：

```bash
python scripts/smoke_model_diff.py
```

退出码为 0。真实 HTTP 请求依次完成 profile、两次 compile、版本列表、版本详情、比较和下载，全部返回 200。P0 核对如下：

| P0 | 实际断言与结果 |
| --- | --- |
| 版本创建与列表 | 同一组合成零售 CSV 编译两次，生成不同 ID；列表中的元数据与两次编译响应完全一致。通过。 |
| 版本详情 | 第二版详情的版本元数据及完整蓝图与实际提交的蓝图一致。通过。 |
| 三类差异 | `dwd_sales` 表说明修改、`quantity` 字段说明修改、`sales_product` 关系新增均被准确识别；逐项核对属性名和前后值。通过。 |
| JSON 下载 | HTTP 200，`application/json`，附件名 `model-diff.json`；内容与比较接口完整相等。通过。 |

实际末尾输出：

```text
PASS：零售示例 CSV 经真实 HTTP profile 和两次 compile；版本列表、详情、表/字段/关系差异和 JSON 下载均符合预期。
```

### #22 将数据模型关系导出为 Mermaid 图

执行命令（仓库根目录）：

```bash
python scripts/smoke_model_lineage_export.py
```

退出码为 0；运行真实本地 HTTP 服务与 Playwright Chromium，不使用模拟导出响应。P0 核对如下：

| P0 | 实际断言与结果 |
| --- | --- |
| 真实工作台导入编译 | 浏览器选择三份合成零售 CSV，探查、审核蓝图并编译，实际导出响应与 HTTP 校验结果一致。通过。 |
| 图内容 | SVG 显示全部表与字段；11 个节点、8 条读取依赖、1 条 `product_id` 外键；连线和关联字段标签逐一核对。通过。 |
| 复制与下载 | 真实剪贴板内容及实际下载的 `.mmd` 文件与导出源码完全相等。通过。 |
| 只读约束 | 导出、复制及下载前后的编辑器、版本详情、SQLite 下载内容和数据目录文件哈希不变。通过。 |
| 首次进入与重置 | 无模型时无 SVG、复制和下载不可用；切换导入类型后恢复同样空态。通过。 |
| 孤表与零关系 | 挂载真实组件并请求真实导出接口；保留孤表及字段、关系数为零，仍能绘图、复制及下载。通过。 |

实际输出：

```text
真实工作台通过：CSV 上传、编译、SVG、复制和下载；继续验证孤表。
孤表验证：真实组件开发服务器已启动。
孤表验证：收到导出响应。
孤表验证：SVG 已绘制。
孤表验证：复制和下载通过。
浏览器通过：真实 CSV 上传、探查和编译，表与字段 SVG、剪贴板、.mmd、模型一致性、首次/重置空态及孤表零关系导出。
PASS：模型 Mermaid 真实 HTTP 与浏览器导出，11 张表、8 条读取边、1 条外键、孤表零关系及模型只读验证。
```

两单的补充自动化校验：

```bash
python -m pytest tests/test_model_versions_http.py tests/test_model_lineage_export.py -q
```

实际结果：`15 passed in 3.10s`，退出码 0。

### WorkBuddy 实机回放：未完成，不能认定前置人工审计全部通过

当前执行环境没有可调用的 WorkBuddy 工具：`command -v workbuddy` 无结果，进程名及常见应用安装目录中也未发现 WorkBuddy。现有证据为真实 HTTP 和 Playwright Chromium 自动化，**不是 WorkBuddy 实机回放**。本仓库没有可核验的 WorkBuddy 会话、录像或回放文件，不能据此标记该项通过。

补证要求：在安装 WorkBuddy 的实机上打开本仓库，记录版本/日期、会话或回放标识，按上述两单 P0 逐项操作并保存连续回放及关键截图；尤其保留版本详情与 JSON 下载、SVG 字段及关联键、复制/下载内容、空态/重置和孤表验证。脱敏后把可访问的证据位置与结果补入此记录。完成前，该项保持待验收。

## 本任务 Studio 浏览器验收

### 实际运行路径与数据

在仓库根目录按 `.github/workflows/verify.yml` 中的原命令运行：

```bash
python scripts/smoke_model_version_compare.py --screenshots-dir "${TMPDIR}/model-version-compare-screenshots"
```

本轮按 Dashboard job 的专用步骤重跑，`TMPDIR` 实际为 `/tmp/model-version-compare-review-round3-final`，退出码为 0；完整命令输出保存在 `/tmp/model-version-compare-review-round3-final/verify-dashboard.log`，其中本任务证据是专用冒烟末尾段，不采用此前或其他功能的日志。执行环境与工作树绝对路径为 `/data/factory-workspaces/auto-20261215-warehouse-model-version-compare`；脚本在隔离临时目录启动本地服务（`WAREHOUSE_STUDIO_DATA` 指向临时数据目录），使用内嵌合成 CSV `records.csv`，浏览器实际打开 `http://127.0.0.1:<随机端口>/studio` 的“模型版本差异”面板。真实请求路径为 `GET /health`、`POST /api/demo/v2/profile`、三次 `POST /api/demo/v2/compile`、页面加载时的 `GET /api/demo/v2/model-versions`、`POST /api/demo/v2/model-diff` 和实际下载用的 `GET /api/demo/v2/model-diff/{左侧版本 ID}/{右侧版本 ID}.json`；比较请求均返回 HTTP 200。此处 `<随机端口>` 由冒烟脚本动态分配，不是固定端口或模拟响应。

本次冒烟实际输出的三个版本 ID（依次为原版、变更版、仅排序版）：

```text
7f0f742ec0b546a0854529c1ae11c7f9,e1a81bfbf73f4e148248189c6ade94e6,14027cfce15a46b9b090e4e47b6c7396
```

### 比较方向与结果

| 场景 | 左侧（变更前）→ 右侧（变更后） | 实际核对结果 |
| --- | --- | --- |
| 正向比较 | 原版 `7f0f742ec0b546a0854529c1ae11c7f9` → 变更版 `e1a81bfbf73f4e148248189c6ade94e6` | 摘要为新增 3、删除 6、修改 1，共 10 项。确认 `dim_records` 删除项保留旧版完整字段定义（`id`、`amount`、`category`）；`ods_records.amount` 从 `integer` 改为 `text`；`ods_records.category` 被删除；原关系 `ods_records(id) → dim_records(id)` 在删除项中保留旧定义。所有表、字段、关系卡片的完整 JSON 均逐项与比较 API 响应相等。通过。 |
| 反向比较 | 变更版 `e1a81bfbf73f4e148248189c6ade94e6` → 原版 `7f0f742ec0b546a0854529c1ae11c7f9` | 摘要为新增 6、删除 3、修改 1，共 10 项；`ods_records.amount` 按方向反转为 `text` → `integer`，并逐项核对所有完整定义。通过。 |
| 仅排序比较 | 变更版 `e1a81bfbf73f4e148248189c6ade94e6` → 仅调整表、字段、关系顺序的版本 `14027cfce15a46b9b090e4e47b6c7396` | 新增、删除、修改和总数均为 0；三组显示“没有差异”，不显示空定位索引。通过。 |
| 相同版本保护 | 原版 → 原版 | 比较按钮禁用并显示“左右版本必须不同。”；摘要和下载链接均不存在。通过。 |

### 差异定位与下载

差异索引的 10 个链接均与其对应卡片的精确分类、变更标签、身份名和 DOM 锚点一一匹配；表名采用精确匹配，避免 `dim_records` 与 `dim_records_audit` 前缀混淆。实际逐项定位了 `删除 · dim_records`、`删除 · ods_records.category` 和 `删除 · ods_records(id) → dim_records(id)`；字段项通过键盘 Enter 激活。每次定位后目标卡片均获得焦点并完整位于视口内，URL 路由保持不变。实际点击下载得到 `model-diff.json`，下载 JSON 与比较接口响应深度相等。页面 JavaScript 错误、`console.error` 和 HTTP 5xx 均为 0；Chromium 版本为 `159.0.8154.6`。

### 截图证据

以下文件均由本轮 `.github/workflows/verify.yml` Dashboard job 中本任务专用 Studio 冒烟直接生成，并从 `/tmp/model-version-compare-review-round3-final/model-version-compare-screenshots/` 归档至仓库；归档文件与原始 PNG 的 SHA-256 已逐一核对一致：

| 证据 | 仓库内实际路径 | 内容 |
| --- | --- | --- |
| 正向比较 | `docs/screenshots/model-version-compare/model-version-compare-forward.png` | 原版 → 变更版的差异摘要与各组定义。SHA-256：`f62704adcab61b0577909fa30e98ce17988d443c57ff544ebee267ed8cc433a5` |
| 删除关系定位 | `docs/screenshots/model-version-compare/model-version-compare-located-removed-relationship.png` | 点击差异索引后定位到已删除关系及其旧版定义。SHA-256：`241568fabd9661450a761932ec59672b1f68c3a026deba386ae54b9e29707ac3` |
| 反向比较 | `docs/screenshots/model-version-compare/model-version-compare-reverse.png` | 变更版 → 原版，显示反向差异摘要与字段值。SHA-256：`b0ad265aa1e6ab643ce48103b7164ebb93d1f69100555c94ea36d538ebe8cf52` |
| 仅排序零差异 | `docs/screenshots/model-version-compare/model-version-compare-sorted-only.png` | 仅调整排序后显示零差异。SHA-256：`ef7b62802fe6b41bea790fb49677b209e209638aa1c6aafe9ca7836a92f7d30d` |

本次专用 Studio 冒烟的实际末尾输出（不是前置功能日志）：

```text
MODEL_VERSION_COMPARE_SCREENSHOT_FORWARD=/tmp/model-version-compare-review-round3-final/model-version-compare-screenshots/model-version-compare-forward.png
MODEL_VERSION_COMPARE_SCREENSHOT_LOCATED_REMOVED_RELATIONSHIP=/tmp/model-version-compare-review-round3-final/model-version-compare-screenshots/model-version-compare-located-removed-relationship.png
MODEL_VERSION_COMPARE_SCREENSHOT_REVERSE=/tmp/model-version-compare-review-round3-final/model-version-compare-screenshots/model-version-compare-reverse.png
MODEL_VERSION_COMPARE_SCREENSHOT_SORTED_ONLY=/tmp/model-version-compare-review-round3-final/model-version-compare-screenshots/model-version-compare-sorted-only.png
CHROMIUM_VERSION=159.0.8154.6
浏览器比较校验通过：表/字段/无名关系定位、完整旧版定义、真实 JSON 下载、正反向值、排序零差异、移动视口及同版本保护均正确；页面错误、console.error 和 HTTP 5xx 均为 0。
MODEL_VERSION_COMPARE_VERSIONS=7f0f742ec0b546a0854529c1ae11c7f9,e1a81bfbf73f4e148248189c6ade94e6,14027cfce15a46b9b090e4e47b6c7396
MODEL_VERSION_COMPARE_SCREENSHOT_DIR=/tmp/model-version-compare-review-round3-final/model-version-compare-screenshots
浏览器实跑通过：差异项定位、删除项完整旧版定义、JSON 下载、正反向比较和仅调整排序的零差异比较均符合预期。
```

### 工作流与 Docker 验证

本轮按 `.github/workflows/verify.yml` 重跑离线与 Python CI 命令集，结果均为退出码 0：离线模型和实验室校验、离线评估通过；SCD2 随机及边界场景验证通过；`python -m pytest tests -q` 为 `1159 passed`，`python -m pytest tests/test_group_summary.py -q` 为 `2 passed`，`python scripts/smoke_query_presets.py` 通过。Dashboard 工作流命令集已完成，退出码为 0；本任务 Studio 专用冒烟另由上节所列独立日志直接证明。

Docker 工作流默认主机端口 `18080` 被环境代理 `mihomo`（PID `3531097`）占用，因此未停止或干扰该进程；使用 `WAREHOUSE_PORT=18081` 保持同一 Compose 构建、健康等待和 Studio curl 验证。`docker compose up --build --wait` 成功，容器健康检查通过，`curl --fail --silent http://localhost:18081/studio` 返回 HTTP 200（678 字节），随后 `docker compose down --remove-orphans -v` 清理成功。该端口调整只隔离本机冲突，不改变镜像或服务验证路径。
