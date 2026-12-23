# 模型下游影响示例

`blueprint.json` 是一个可直接交给 `warehouse-model-downstream-impact` 的最小模型蓝图。四个模型按数仓分层串成一条订单链路：

```text
ods_orders -> dwd_orders -> dws_orders -> ads_orders
```

首次使用前，请先在仓库根目录执行 `python -m pip install -e .` 安装命令入口；下列示例命令均从仓库根目录运行。

`source` 表示模型读取的来源。`orders` 是 ODS 的外部源表，不属于蓝图中的模型节点。`standalone_model` 没有来源，也没有上游或下游依赖，用来展示独立模型。

## 查询 `dwd_orders`

从仓库根目录执行：

```bash
warehouse-model-downstream-impact \
  examples/downstream_impact/blueprint.json dwd_orders --json
```

也可以进入本目录后使用相对路径：

```bash
cd examples/downstream_impact
warehouse-model-downstream-impact blueprint.json dwd_orders --json
```

`--json` 输出可供脚本消费的依赖结果。选中 `dwd_orders` 时，直接上游是 `ods_orders`，距离为 1；直接下游是 `dws_orders`，距离为 1；`ads_orders` 经由 `dws_orders` 到达，属于距离为 2 的多级下游。输出的关键内容如下：

```json
{
  "table": {
    "name": "dwd_orders",
    "layer": "DWD",
    "source": "ods_orders"
  },
  "upstream": [
    {
      "name": "ods_orders",
      "layer": "ODS",
      "source": "orders",
      "distance": 1
    }
  ],
  "downstream": [
    {
      "name": "dws_orders",
      "layer": "DWS",
      "source": "dwd_orders",
      "distance": 1
    },
    {
      "name": "ads_orders",
      "layer": "ADS",
      "source": "dws_orders",
      "distance": 2
    }
  ],
  "unresolved": []
}
```

查询 ODS 节点可以查看完整的三级下游链路：

```bash
warehouse-model-downstream-impact \
  examples/downstream_impact/blueprint.json ods_orders --json
```

此时 `downstream` 依次包含 `dwd_orders`、`dws_orders` 和 `ads_orders`，距离分别为 1、2、3。查询独立模型则不会发现任何依赖：

```bash
warehouse-model-downstream-impact \
  examples/downstream_impact/blueprint.json standalone_model --json
```

## 查询未知模型

目标表必须存在于 `tables`。例如查询 `missing_model` 会以退出码 2 失败，并在标准错误输出：

```bash
warehouse-model-downstream-impact \
  examples/downstream_impact/blueprint.json missing_model --json
# 错误：模型表不存在：missing_model
```

该命令不会把未知目标当作独立模型，也不会生成依赖结果。

## 目录输入与详细报告

`catalog/` 是一个可直接扫描的模型目录示例。目录扫描只读取顶层、按文件名排序的 `*.json` 文件；不会递归读取子目录。文件可以是带 `tables` 的蓝图、Studio 导出的 `blueprint` 包装对象，或含 `name` 与 `columns`/`fields` 的单模型 JSON。模型名称来自 `name`，`source` 和 `depends_on` 是显式依赖元数据；工具不会执行 SQL 或从 SQL 文本推断依赖。模型定义里的 `path` 用于报告中的定位，未声明时使用包含该定义的 JSON 文件路径；详细报告还保留定义来源 JSON，便于追溯。

目录示例同时演示分叉、合流、未知引用、孤立模型和循环依赖。查询 `dwd_orders`：

```bash
warehouse-model-downstream-impact \
  examples/downstream_impact/catalog dwd_orders
```

默认输出详细中文清单。该查询有 4 个已知下游：直接下游为 `dws_daily`、`dws_region`、`ads_summary`，间接下游为 `ads_report`。拓扑复核顺序从目标模型开始，只排序目标和已知下游：

```text
dwd_orders -> dws_daily -> dws_region -> ads_summary -> ads_report
```

这里的顺序依据依赖关系，而不是简单按距离排序。每个模型只展示一条确定的最短解释路径，同时保留该模型的全部直接依赖依据；不会把所有可能路径展开成重复清单。

可以把人工阅读版本写入 Markdown，把机器读取的详细版本写入临时目录：

```bash
IMPACT_DIR="$(mktemp -d "${TMPDIR:-/tmp}/warehouse-downstream-impact.XXXXXX")"
warehouse-model-downstream-impact \
  examples/downstream_impact/catalog dwd_orders \
  --markdown --output "$IMPACT_DIR/dwd-orders-impact.md"
cat "$IMPACT_DIR/dwd-orders-impact.md"

warehouse-model-downstream-impact \
  examples/downstream_impact/catalog dwd_orders \
  --json --details --output "$IMPACT_DIR/dwd-orders-impact.json"
python -m json.tool "$IMPACT_DIR/dwd-orders-impact.json"
```

单独使用 `--json` 时仍保持旧版 `table`、`upstream`、`downstream`、`unresolved` 四个顶层键，适合不希望改变现有解析器的脚本；`--json --details` 才会包含目录来源、拓扑顺序、解释路径和直接依赖证据等扩展信息。`--output` 只写入指定报告文件，不会改写输入目录。

在详细 JSON 中，下游条目的 `path` 是从目标模型到该下游的依赖链（模型名列表），不是文件路径；`model_path` 是模型声明路径，来自输入定义的 `path`，未声明时回退为定义来源 JSON 的路径；`definition_path` 始终指向提供该模型定义的 JSON 文件。

`ads_summary` 的元数据故意引用未知的 `missing_calendar`。这表示当前目录解析不完整，不能据此宣称没有影响；`standalone_model` 只能报告“无已知下游”，不能把未知引用当作不存在。`cycle_a` 与 `cycle_b` 互相依赖，并共同影响 `cycle_report`；循环成员及被循环阻塞的模型无法可靠地线性排序，报告会明确标记这一限制。

此目录报告与[模型版本差异](../../README.md#模型版本差异)是两项独立功能：这里分析一个模型集合中的表级下游影响，不比较前后版本，不生成字段变更清单或字段级血缘，不执行 SQL，也不对实际运行结果作结论。
