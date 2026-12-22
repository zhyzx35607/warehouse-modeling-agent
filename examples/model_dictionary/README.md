# 模型字典样例

本目录提供用于本地验证模型字段字典导出的合成样例，不包含真实业务数据。`models.json` 中包含 `orders_daily` 和 `inventory_snapshot` 两个模型，覆盖常见类型、说明、来源、默认值，以及带逗号、引号和换行的文本字段。现有 CSV 文件是 `warehouse-model-export` 的单模型和全模型导出样例。

先按仓库主 README 的[安装步骤](../../README.md#安装导出命令)安装项目，并从仓库根目录运行以下命令。`warehouse_export_dir` 是该安装步骤创建的临时输出目录：

```bash
warehouse-model-dictionary examples/model_dictionary --output "$warehouse_export_dir/model-dictionary.md"
warehouse-model-dictionary examples/model_dictionary --model orders_daily --output "$warehouse_export_dir/orders_daily.md"
```

第一条命令按文件名顺序读取本目录下一级的 JSON 文件并输出所有模型；第二条只输出名为 `orders_daily` 的模型。省略 `--output` 时 Markdown 会写到标准输出。该命令默认使用 Markdown，若传入其他 `--format`，则沿用 `warehouse-model-export` 支持的格式。
