# 字段级血缘 CLI 样例

`blueprint.json` 是可供 `warehouse-column-lineage` 读取的合成订单蓝图，展示从源表金额到每日收入报表字段的映射：

```text
ods_orders.amount -> dwd_orders.amount -> dws_orders.revenue -> ads_orders.revenue
```

`ods_orders.source` 指向外部源表 `orders`。后续模型的 `source` 指向蓝图中的上游模型；字段通过 `source_column` 指定上游字段，`expression` 使用解析器支持的 `identity` 或 `sum` 等操作记录拷贝或聚合逻辑。DWS 的 `revenue` 由 `amount` 按 `order_date` 汇总，ADS 再沿用该指标。

在仓库根目录安装项目命令后，可查询报表收入的上游来源：

```bash
python -m pip install -e .
warehouse-column-lineage --models examples/column_lineage --model ads_orders --field revenue --direction upstream
```

也可从源字段向下追踪影响：

```bash
warehouse-column-lineage --models examples/column_lineage --model ods_orders --field amount --direction downstream
```

此样例使用 `tables` 蓝图格式，文件位于目录中以便命令按 `--models` 读取。查询只处理本地 JSON，不要求看板、数据库或真实业务数据。
