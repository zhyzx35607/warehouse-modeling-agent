# 模型数据字典 Round 3 审核证据

## 两个提交的实际差异

对照命令：`git show --stat f233f9e`、`git show --stat 2102f5b`。

| 提交 | 实际变更 | 作用 |
| --- | --- | --- |
| `f233f9e` | 7 个文件，450 行新增、53 行删除 | 功能实现与用户文档：CLI、字段解析/渲染、3 个新 CLI 测试、真实入口冒烟、README；工作流把冒烟加入 Python job。 |
| `2102f5b` | 4 个审计文件，769 行新增 | 不改功能代码、测试或工作流；新增多模型 JSON 样例、真实导出的 Markdown/CSV，以及首个提交的 patch 快照。 |

首个提交的重点差异：

- `.github/workflows/verify.yml` 在 Python job 原有 `python scripts/smoke_query_presets.py` 后，新增 `python scripts/smoke_data_dictionary.py`。
- 新增 `tests/test_model_data_dictionary_cli.py` 的 3 个测试：Markdown 的模型筛选与字段顺序；CSV 的筛选、顺序和元数据；未找到模型及多模型未指定 `--model` 时返回错误。测试同时覆盖显式 `null` 默认值与无默认值的区别、缺失说明标记。
- `warehouse_modeling_agent/model_export/cli.py` 增加 `--model` 多模型选择与 `csv` 格式；单模型仍可省略选择，多模型必须选择，缺失或重名模型会报错。
- `warehouse_modeling_agent/model_export/core.py` 新增默认值解析与 JSON 安全转换，区分未声明默认值与显式 `null`；抽取共用的来源位置、默认值展示函数，增加 CSV 渲染，并将 Markdown 从 4 列扩为 6 列。`comment`/`description` 别名、来源表/列/表达式、可空性校验、主键非空和字段顺序保留均为原有能力，不算本次新增。缺失说明/来源显示 `（未提供）`，未声明默认值显示 `（无默认值）`。
- `README.md` 新增模型 JSON 示例、正式 CLI 命令、字段语义和默认值说明。

第二个提交的 `docs/audit/f233f9e-model-data-dictionary.patch` 记录首提交差异；同目录的 JSON、Markdown、CSV 是真实入口冒烟样例及其结果。它们以 `orders_daily` 为目标模型，并包含排除用的 `inventory_snapshot` 哨兵字段。

### 工作流的实际差异

以下节选来自 `git show f233f9e -- .github/workflows/verify.yml`，没有删减或替换原有检查：

```diff
       - run: python -m pytest tests -q
       - run: python -m pytest tests/test_group_summary.py -q
       - run: python scripts/smoke_query_presets.py
+      - run: python scripts/smoke_data_dictionary.py
   dashboard:
```

### 既有测试零改动，新增 3 个聚焦测试

以下命令覆盖两个提交，实跑无输出、退出码为 0：

```bash
git diff f233f9e^ 2102f5b --exit-code -- \
  tests/test_model_export.py tests/test_model_export_cli.py \
  tests/test_model_artifact_export.py scripts/smoke_model_artifact_export.py
```

因此，原有的查询结果导出、JSON/Markdown/SQL CLI、标准输入、错误输入、中文字段、来源、关联关系及 SQLite 建表执行测试均保留，没有为适配新功能而放松断言。新增测试全部位于独立文件 `tests/test_model_data_dictionary_cli.py`。下面是该新文件的实际新增行节选：

```diff
+    assert main([str(input_path), "--model", "目标模型", "--format", "markdown"]) == 0
```

```diff
+    assert markdown.index("| 会员编号 |") < markdown.index("| 交易总额 |")
+    assert markdown.index("| 交易总额 |") < markdown.index("| 显式空值默认 |")
+    assert "（未提供）" in markdown
+    assert "（无默认值）" in markdown
+    assert "| 显式空值默认 | TEXT | 是 | null |" in markdown
```

```diff
+    assert rows[0] == ["模型名", "字段名", "类型", "可空", "默认值", "描述", "来源位置"]
+    assert [row[1] for row in rows[1:]] == ["会员编号", "交易总额", "显式空值默认"]
+    assert all(row[0] == "目标模型" for row in rows[1:])
```

第三个测试还分别断言不存在的模型、多模型未指定 `--model` 返回退出码 2，标准输出为空且标准错误包含明确中文提示。新增 `scripts/smoke_data_dictionary.py` 则不是直接调用 `main()`：它创建临时多模型 JSON，经 `sys.executable -m warehouse_modeling_agent.model_export` 启动 3 个真实子进程，逐单元格核对终端 CSV、文件 CSV 和 Markdown，并检查错误流为空及模型哨兵未泄漏。

### CLI 的实际差异

来自 `git show f233f9e -- warehouse_modeling_agent/model_export/cli.py` 的参数差异：

```diff
-        choices=("json", "markdown", "sql"),
+        choices=("json", "markdown", "csv", "sql"),
```

```diff
+    parser.add_argument(
+        "--model",
+        metavar="模型名",
+        help="从含多个模型的 JSON 中按名称选择模型；单模型输入可省略",
+    )
```

入口先选择模型再走原有字典构建流程，并注册 CSV renderer：

```diff
-        model = json.loads(_read_input(args.input))
+        model = _select_model(json.loads(_read_input(args.input)), args.model)
         dictionary = build_field_dictionary(model)
```

```diff
             "json": render_dictionary_json,
             "markdown": render_dictionary_markdown,
+            "csv": render_dictionary_csv,
             "sql": render_create_table_sql,
```

新增 `_select_model` 处理 `models` 容器：空数组、非数组、空选择名、未匹配和重名均拒绝；多模型不允许静默取第一个；原有单模型输入无需添加参数。

### 字段解析与展示的实际差异

来自 `git show f233f9e -- warehouse_modeling_agent/model_export/core.py` 的默认值解析节选：

```diff
+    default_value_present = field.get(
+        "default_value_present",
+        "default_value" in field or "default" in field,
+    )
+    if not isinstance(default_value_present, bool):
+        raise ValueError(f"字段 {name} 的 default_value_present 必须是布尔值")
```

```diff
+    if default_value_present:
+        normalized["default_value_present"] = True
+        normalized["default_value"] = _json_safe_value(
+            field.get("default_value", field.get("default"))
+        )
+    return normalized
```

没有声明默认值时不添加默认值元数据，兼容原有字典结构；显式 `null` 保留“已声明”标记。新增 `_json_safe_value` 处理日期、Decimal、非有限浮点数和嵌套默认值，使其可安全导出 JSON。原有可空性仍严格接收布尔值，主键仍强制非空。

Markdown 列及默认值展示的实际新增行：

```diff
-        "| 字段名 | 类型 | 说明 | 来源 |",
-        "| --- | --- | --- | --- |",
+        "| 字段名 | 类型 | 可空 | 默认值 | 说明 | 来源位置 |",
+        "| --- | --- | --- | --- | --- | --- |",
```

```diff
+def _field_default_display(field: Mapping[str, Any]) -> str:
+    if not field.get("default_value_present", False):
+        return "（无默认值）"
+    value = field.get("default_value")
+    if value is None:
+        return "null"
```

Markdown 与新 CSV renderer 均复用 `_field_source`、`_field_default_display`，均逐个遍历原字段列表，不排序；CSV 使用 `csv.writer` 正确引用带逗号的类型和表达式。来源拼接原逻辑被抽为共用函数，新增缺失来源标记，不是另写一套解析规则。

### 第二个提交仅增加审计材料

`git show --name-status --format= 2102f5b` 的实际结果：

```text
A	docs/audit/f233f9e-model-data-dictionary-orders-daily.csv
A	docs/audit/f233f9e-model-data-dictionary-orders-daily.md
A	docs/audit/f233f9e-model-data-dictionary-smoke.json
A	docs/audit/f233f9e-model-data-dictionary.patch
```

完整 patch 的字节一致性也已实跑确认，以下命令退出码 0：

```bash
git show --format=fuller f233f9e | cmp - docs/audit/f233f9e-model-data-dictionary.patch
```

本 Round 3 提交仅补充本审核文档，不再改动功能、工作流或测试。

## README 临时模型实跑

以下执行使用 README 中同一份虚构多模型 JSON，输入和输出均在临时目录 `/tmp/warehouse-data-dictionary-readme-run/`。通过正式模块入口 `python -m warehouse_modeling_agent.model_export` 运行，3 条命令均退出码 0，并生成 Markdown、CSV、SQL 文件；在 Markdown 与 CSV 中均检查不到 `inventory_snapshot` 或 `sku_count`。

README 第 203 行起创建虚构输入，第 246 行起的实际导出命令如下；本轮设置 `TMPDIR=/tmp/warehouse-data-dictionary-readme-run` 后原样执行：

```bash
python -m warehouse_modeling_agent.model_export "$TMPDIR/daily-orders-model.json" \
  --model daily_orders --format markdown --output "$TMPDIR/daily-orders-dictionary.md"
python -m warehouse_modeling_agent.model_export "$TMPDIR/daily-orders-model.json" \
  --model daily_orders --format csv --output "$TMPDIR/daily-orders-dictionary.csv"
python -m warehouse_modeling_agent.model_export "$TMPDIR/daily-orders-model.json" \
  --model daily_orders --format sql --output "$TMPDIR/daily-orders.sql"
```

实际生成的 Markdown：

```markdown
# daily_orders

虚构的每日订单汇总模型

## 字段字典

| 字段名 | 类型 | 可空 | 默认值 | 说明 | 来源位置 |
| --- | --- | --- | --- | --- | --- |
| order_date | DATE | 否 | （无默认值） | 订单日期 | orders.created_at |
| order_count | INTEGER | 否 | 0 | （未提供） | COUNT(*) |

## 关联关系

（暂无关联关系）
```

实际生成的 CSV：

```csv
模型名,字段名,类型,可空,默认值,描述,来源位置
daily_orders,order_date,DATE,否,（无默认值）,订单日期,orders.created_at
daily_orders,order_count,INTEGER,否,0,（未提供）,COUNT(*)
```

结果逐项证明：只导出 `daily_orders`，字段仍按输入的 `order_date`、`order_count` 排列；两字段均为不可空；未声明默认值显示 `（无默认值）`、显式默认值显示 `0`；来源表与列组合为 `orders.created_at`、来源表达式保留为 `COUNT(*)`；未提供的 `order_count` 说明显示 `（未提供）`。

## 临时多模型冒烟与补充边界实跑

本轮还原样执行了工作流新增命令：

```bash
python scripts/smoke_data_dictionary.py
```

它生成的临时 `models.json` 与已提交的 `docs/audit/f233f9e-model-data-dictionary-smoke.json` 内容相同。实际运行的 3 个子进程均打印 `EXIT CODE: 0`，最终输出：

```text
通过：真实 CLI 筛选 orders_daily；核对终端 CSV、Markdown 和 CSV 文件，包含字段顺序、类型、可空、默认值、描述及来源位置。
```

为便于审阅，本轮也用同一正式模块入口将持久化的同内容样例再次导出到临时目录，并与第二个提交的产物做字节比较；以下全部退出码 0：

```bash
python -m warehouse_modeling_agent.model_export docs/audit/f233f9e-model-data-dictionary-smoke.json \
  --model orders_daily --format markdown --output "$TMPDIR/orders-daily.md"
python -m warehouse_modeling_agent.model_export docs/audit/f233f9e-model-data-dictionary-smoke.json \
  --model orders_daily --format csv --output "$TMPDIR/orders-daily.csv"
cmp "$TMPDIR/orders-daily.md" docs/audit/f233f9e-model-data-dictionary-orders-daily.md
cmp "$TMPDIR/orders-daily.csv" docs/audit/f233f9e-model-data-dictionary-orders-daily.csv
```

实际 Markdown 全文：

```markdown
# orders_daily

每日订单汇总。

## 字段字典

| 字段名 | 类型 | 可空 | 默认值 | 说明 | 来源位置 |
| --- | --- | --- | --- | --- | --- |
| order_id | BIGINT | 否 | 0 | 订单唯一标识。 | ods_orders.order_id |
| customer_id | VARCHAR(32) | 是 | unknown | 下单客户编号。 | ods_orders.customer_id |
| discount_amount | DECIMAL(12, 2) | 是 | 0.00 | （未提供） | COALESCE(SUM(discount), 0) |

## 关联关系

（暂无关联关系）
```

实际 CSV 全文（也与 CLI 标准输出一致）：

```csv
模型名,字段名,类型,可空,默认值,描述,来源位置
orders_daily,order_id,BIGINT,否,0,订单唯一标识。,ods_orders.order_id
orders_daily,customer_id,VARCHAR(32),是,unknown,下单客户编号。,ods_orders.customer_id
orders_daily,discount_amount,"DECIMAL(12, 2)",是,0.00,（未提供）,"COALESCE(SUM(discount), 0)"
```

输入还有 `inventory_snapshot` 模型及 `inventory_only_sentinel` 字段，两者均未出现在结果中。字段保持输入的 `order_id → customer_id → discount_amount` 顺序，而非按名称排序。该组同时验证不可空和可空、数值零和字符串默认值、`description` 别名、表列来源与表达式来源，以及带逗号 CSV 单元格的正确引用。

为排除“显式 null 被当成无默认值”的疑问，另以标准输入调用正式入口（不是直接调用 renderer），两条命令均退出码 0：

```bash
printf '%s\n' '{"name":"null_demo","fields":[{"name":"note","type":"TEXT","default_value":null}]}' | python -m warehouse_modeling_agent.model_export - --format csv
printf '%s\n' '{"name":"null_demo","fields":[{"name":"note","type":"TEXT","default_value":null}]}' | python -m warehouse_modeling_agent.model_export - --format markdown
```

CSV 完整输出及 Markdown 字段行分别为：

```csv
模型名,字段名,类型,可空,默认值,描述,来源位置
null_demo,note,TEXT,是,null,（未提供）,（未提供）
```

```markdown
| note | TEXT | 是 | null | （未提供） | （未提供） |
```

这与 README 示例的 `（无默认值）` 明确不同，且缺失的说明、来源均未被推测补齐。仓库审计材料只有上述 JSON、Markdown、CSV 和 patch，没有声称存在未提交的 `.log` 文件。

## 工作流验证与安全检查

本轮重新核对并按 `.github/workflows/verify.yml` 的实际 `run` 命令执行了非 Docker jobs：`offline` 的 3 条 Python 命令、`python` job 从依赖安装到字典冒烟的全部 9 条命令，以及 `dashboard` job 的安装、构建、Node 测试和全部浏览器/API smoke。最终 Python 全套测试为 `1213 passed, 670 warnings`，独立分组测试为 `2 passed`，模型导出相关 4 个测试文件为 `18 passed`；警告来自现有依赖/测试，不影响退出码。Dashboard 构建和 Node/browser smoke 均以 0 退出，包括本轮续跑的字段契约导出、schema diff、字段影响、schema 变更预览和模型测试结果 smoke。

正式模型字典入口另经 `python scripts/smoke_data_dictionary.py` 验证；README 三种导出命令、临时 `orders_daily` 的 Markdown/CSV 与提交审计产物字节一致、显式 `null` 默认值的 stdin CSV/Markdown 实跑均通过。旧 `python3 scripts/smoke_model_artifact_export.py` 也通过，4 字段的 JSON/Markdown/SQL 保持一致，生成 SQL 可在独立 SQLite 执行。

Docker job 未在本轮重跑：已有记录显示镜像拉取遇 TLS 网络超时，且用户明确要求无需为镜像网络故障重跑整套容器环境。故本记录不把 Docker job 记作通过；其余三个 job 的本地 `run` 步骤均通过。

敏感信息检查使用 Gitleaks 对工作树进行脱敏扫描，退出码为 0、发现数为 0。新增审计样例仅含虚构模型、字段和来源，无真实业务数据或凭据。暂存前后均执行 `git diff --check`，检查源码补丁和新增审计文档的空白错误。
