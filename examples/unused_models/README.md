# 未使用模型示例

本目录是 `warehouse-model-unused-models` 的脱敏演示输入。所有模型名和依赖都是虚构的，不包含真实业务数据。命令接收一个目录：只按文件名排序读取该目录顶层的 `*.json`，每个文件都必须是含 `tables` 数组的蓝图；子目录不会自动递归读取。不同文件中的表按 `tables[].name` 合并，`source` 指向另一模型时表示依赖。

## 示例关系

```text
ods_customer -> dwd_customer -> dws_customer_monthly
                                      ├-> ads_customer_monthly
                                      └-> ads_customer_retention
```

每个模型单独放在一个 JSON 文件中。两个叶子模型 `ads_customer_monthly` 和 `ads_customer_retention` 没有下游，因此是本例的未使用候选；其对应文件分别是 `04_ads_customer_monthly.json` 和 `05_ads_customer_retention.json`。上游模型有下游，不属于叶子候选。

## 运行

从仓库根目录运行：

```bash
warehouse-model-unused-models examples/unused_models
```

用 `--json` 输出机器可读结果；`--output PATH` 可将结果写入指定文件：

```bash
warehouse-model-unused-models examples/unused_models --json
warehouse-model-unused-models examples/unused_models --output /tmp/unused-models.json --json
```

`no_candidates/` 是单独的无候选 smoke 输入，不会被上面的目录调用递归读取。目录中的 `cycle_alpha.json` 与 `cycle_beta.json` 互相引用；两者在环中都有下游，所以没有叶子候选。单独检查它：

```bash
warehouse-model-unused-models examples/unused_models/no_candidates --json
```
