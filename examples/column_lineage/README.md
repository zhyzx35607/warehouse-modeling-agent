# 字段级血缘 CLI 样例

`blueprint.json` 是可供 `warehouse-column-lineage` 读取的合成订单蓝图，展示从源表金额到每日收入报表字段的完整映射：

```text
ods_orders.amount -> dwd_orders.amount -> dws_orders.revenue -> ads_orders.revenue
```

`ods_orders.source` 指向外部源表 `orders`。后续模型的 `source` 指向蓝图中的上游模型；字段通过 `source_column` 指定上游字段，`expression` 使用解析器支持的 `identity` 或 `sum` 等操作记录拷贝或聚合逻辑。DWS 的 `revenue` 由 `amount` 按 `order_date` 汇总，ADS 再沿用该指标。

## 完整链路

在仓库根目录安装项目命令后，可查询报表收入的上游来源：

```bash
python -m pip install -e .
warehouse-column-lineage --models examples/column_lineage --model ads_orders --field revenue --direction upstream
```

也可从源字段向下追踪影响：

```bash
warehouse-column-lineage --models examples/column_lineage --model ods_orders --field amount --direction downstream
```

使用 `--json` 可以查看结构化结果；完整链路中，`ads_orders.revenue` 的上游会包含 `dws_orders.revenue`、`dwd_orders.amount`、`ods_orders.amount` 以及外部源字段 `orders.amount`，而 `ods_orders.amount` 的下游会到达 `ads_orders.revenue`。

## 不存在的字段

查询蓝图中不存在的字段时，命令仍会成功，但不会猜测任何关系。例如：

```bash
warehouse-column-lineage --models examples/column_lineage --model ads_orders --field missing_field --direction upstream --json
```

结果中的 `references` 为空，表示没有找到可追踪的字段关系。

## 不完整来源

`incomplete/blueprint.json` 是一个独立的不完整场景，其中 `ads_orphan.amount` 声明的来源表 `missing_model` 不存在：

```bash
warehouse-column-lineage --models examples/column_lineage/incomplete --model ads_orphan --field amount --direction upstream --json
```

该查询的 `references` 为空，`unresolved` 会保留未解析关系及原因：

```json
[
  {
    "source": "missing_model",
    "source_column": "amount",
    "target": "ads_orphan.amount",
    "expression": null,
    "reason": "unknown_source_table"
  }
]
```

此样例使用 `tables` 蓝图格式，文件位于目录中以便命令按 `--models` 读取。CLI 只读取指定目录下的顶层 JSON；因此不完整场景放在独立子目录，避免改变完整示例的默认结果。查询只处理本地 JSON，不要求看板、数据库或真实业务数据。
