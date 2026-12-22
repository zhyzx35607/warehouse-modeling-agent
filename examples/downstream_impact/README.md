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
