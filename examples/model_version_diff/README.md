# 模型版本差异与下游影响

本目录提供两份可直接比较的合成模型版本：`before/` 是变更前版本，`after/` 是变更后版本，每个目录中的 `blueprint.json` 都包含一个模型蓝图。正式命令会读取目录内的 JSON，并合并其顶层定义；本例每个版本只有一个 JSON 文件。

## 运行

在仓库根目录创建临时虚拟环境并安装项目命令（`TMPDIR` 未设置时使用 `/tmp`）：

```bash
MODEL_VERSION_DIFF_DIR="$(mktemp -d "${TMPDIR:-/tmp}/warehouse-model-version-diff.XXXXXX")"
python -m venv "$MODEL_VERSION_DIFF_DIR/venv"
. "$MODEL_VERSION_DIFF_DIR/venv/bin/activate"
python -m pip install -e .
```

输出便于阅读的差异和影响摘要：

```bash
warehouse-model-version-diff \
  examples/model_version_diff/before \
  examples/model_version_diff/after
```

用 `--json` 输出机器可读结果；指定 `--output` 可将报告写入文件：

```bash
warehouse-model-version-diff \
  examples/model_version_diff/before \
  examples/model_version_diff/after \
  --json \
  --output /tmp/model-version-diff-report.json
python -m json.tool /tmp/model-version-diff-report.json
```

## 示例变化

- `ods_orders.amount` 从 `INTEGER`、可空变为 `BIGINT`、非空。
- `ods_orders.obsolete` 被删除，`ods_orders.new_field` 被新增。
- `dwd_orders.source` 从 `ods_orders` 切换为 `ods_orders_archive`；其下游 `dws_orders` 和 `ads_orders` 保持不变。
- `standalone_model` 在两个版本中均独立存在，没有来源或下游依赖。

来源切换让同一个字段变化在两个版本中的下游范围不同：变更前，`ods_orders` 的下游依次为 `dwd_orders`、`dws_orders`、`ads_orders`（距离 1、2、3）；变更后，`ods_orders` 没有下游，而 `ods_orders_archive` 的下游为相同三级链路。`standalone_model` 的上下游在两个版本中都为空。

该示例只比较本地模型定义并报告结构差异及下游影响，不连接数据库、不执行迁移，也不会修改输入文件。
