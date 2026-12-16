# Studio 字段上游来源说明：CI 恢复记录

状态截至 **2026-12-16**。本文区分已从仓库提交与工作流中确认的事实、尚未取得的 CI 失败证据，以及待执行的本地复现；这里的命令是恢复/验证步骤，不代表它们已经运行或通过。

## 已确认的提交与工作流

- 目标失败提交：`3460c75385caf40385b263988796c2af9666acb1`，提交说明为 `feat(continuous_business_upgrades): 点击字段查看上游来源与转换表达式`；其父提交为 `20e8e297b81fc38887b1c39bcd177408f76b1704`。
- 该提交的 `.github/workflows/verify.yml` 定义了 `dashboard` job。该 job 中有浏览器安装步骤、`npm run build`、`node --test tests/*.test.mjs`，并在后续运行 `python3 ../scripts/smoke_upstream_field_explanation.py --screenshots-dir "${TMPDIR}/upstream-field-explanation-screenshots"`。
- 以上只确认目标提交中的工作流配置和预期执行路径，不能据此断言失败发生在 `dashboard` job 的某一步，也不能推断失败原因。

## 未取得的事故证据

- 当前可用材料没有 GitHub Actions run ID/URL、该次运行日志或失败步骤的原始错误输出。因此，实际失败的 job、step、错误信息和触发原因目前均为**未知**；不要把工作流定义中的步骤记作已确认失败步骤。
- 本地复现尚待执行。尚无构建、服务启动、HTTP 检查或字段上游来源浏览器冒烟的结果；目前不能宣称根因已定位、修复有效或验证通过。

## 隔离准备与依赖

在仓库根目录的 Bash shell 中准备临时目录和应用依赖。Python/Node 版本与该工作流一致；npm 的 `--ignore-scripts` 安装不会要求本步骤下载 Playwright 浏览器。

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
```

浏览器冒烟会使用 Playwright 默认缓存，或使用当前 shell 已设置的 `PLAYWRIGHT_BROWSERS_PATH`。不要运行 `npx playwright install`；先确认已有缓存中的 Chromium 可执行。若路径不存在，先准备/指向一个已经安装 Chromium 的缓存，再继续，不要在此恢复流程中下载浏览器。

```bash
browser_executable="$(cd dashboard && node -e 'console.log(require("playwright").chromium.executablePath())')"
test -x "$browser_executable" || {
  printf '找不到现有 Playwright Chromium：%s\n' "$browser_executable" >&2
  exit 1
}
printf '复用 Playwright Chromium：%s\n' "$browser_executable"
```

若 Chromium 已存在但因系统共享库缺失而无法启动，应记录完整错误和环境信息；不要将浏览器下载或系统依赖安装当作已执行的恢复步骤。

## 构建、启动与冒烟

保持虚拟环境激活，在一个终端中将应用数据也放到 `$TMPDIR`，启动生产构建后的看板：

```bash
recovery_data="$(mktemp -d "$TMPDIR/warehouse-upstream-field-data.XXXXXX")"
WAREHOUSE_STUDIO_DATA="$recovery_data" \
  python3 -m warehouse_demo --serve --host 127.0.0.1 --port 8000
```

在另一个终端检查正在运行的 HTTP 服务和 Studio 页面。`/health` 应返回健康状态，`/studio` 应返回成功状态；不要仅以开发服务器启动代替生产构建与服务检查。

```bash
curl -fsS http://127.0.0.1:8000/health
curl -fsS -o /dev/null -w 'Studio HTTP %{http_code}\n' http://127.0.0.1:8000/studio
```

然后在仓库根目录、使用相同虚拟环境和浏览器缓存配置，执行字段来源真实浏览器冒烟：

```bash
export TMPDIR="${TMPDIR:-/tmp}"
mkdir -p "$TMPDIR"
python3 scripts/smoke_upstream_field_explanation.py \
  --screenshots-dir "$TMPDIR/upstream-field-explanation-screenshots"
```

该脚本自行启动临时 API 服务及 Vite 页面，验证合成 CSV 导入和模型编译、已解析的 `SUM(revenue)`、未解析的 `COUNT`、跨模型来源字段选中，以及 ADS 多来源公式；结束时比较临时 CSV 与仓库零售模型样例的 SHA-256 并写出截图。它不替代上面的生产构建服务检查，也不复用那个已启动的 HTTP 进程。只有实际执行并记录输出后，才能把对应本地检查标为通过。

## 复现记录待补

恢复结论前请补齐同一次失败运行的 run ID/URL、提交 SHA、实际 job 名、失败 step 标题、完整错误上下文；本地复现还应记录操作系统、Python/Node/npm 版本、Chromium 可执行路径、构建与 HTTP 检查结果，以及浏览器冒烟的退出码和输出。确认这些证据前，根因和是否恢复均保持未定。
