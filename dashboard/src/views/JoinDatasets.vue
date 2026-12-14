<template>
  <main class="join-page">
    <p class="eyebrow">仓库实验室 / 数据准备</p>
    <h1>关联数据表</h1>
    <p class="intro">导入任意 CSV 数据表，选择两张表和一个或多个关联字段，检查匹配结果后下载完整 CSV 或可执行 SQL。</p>

    <section class="panel">
      <div class="section-heading">
        <div><h2>业务数据表</h2><p>上传 CSV，或载入订单示例；载入后会自动选择 tenant_id + customer_id 复合键。</p></div>
        <button class="secondary" :disabled="!!busy || !!valueMappingBusy || !!columnOperationBusy" @click="loadExamples">载入订单与客户示例</button>
      </div>
      <label class="file-picker">选择 CSV 文件
        <input type="file" accept=".csv,text/csv" multiple :disabled="!!valueMappingBusy || !!columnOperationBusy" @change="uploadFiles" aria-label="导入 CSV 数据表">
      </label>
      <p v-if="uploading" class="hint" role="status">正在导入 {{ uploading }}…</p>
      <p v-if="datasets.length" class="hint">已有 {{ datasets.length }} 张数据表。</p>
    </section>

    <section class="panel quality-panel" aria-labelledby="quality-title">
      <div class="section-heading">
        <div><h2 id="quality-title">数据质量与清理</h2><p>选择已导入的数据表，查看样例中的空值、重复行和格式问题，并可统一字段取值。</p></div>
        <label class="quality-picker">质量检查数据表
          <select v-model="qualityId" :disabled="!!cleanBusy || !!valueMappingBusy || !!columnOperationBusy">
            <option value="">选择数据表</option>
            <option v-for="dataset in datasets" :key="dataset.id" :value="dataset.id">{{ dataset.name }} · {{ dataset.row_count }} 行</option>
          </select>
        </label>
      </div>

      <p v-if="qualityBusy" class="hint" role="status">正在检查样例数据…</p>
      <p v-if="qualityError" class="error" role="alert">{{ qualityError }}</p>
      <template v-if="quality">
        <div class="quality-summary" aria-label="样例数据质量概览">
          <article><span>数据行</span><strong>{{ quality.quality.rows }}</strong></article>
          <article><span>空值单元格</span><strong>{{ quality.quality.missing_cells }}</strong></article>
          <article><span>重复行</span><strong>{{ quality.quality.duplicate_count }}</strong></article>
          <article><span>格式问题组</span><strong>{{ quality.quality.format_issues.length }}</strong></article>
        </div>

        <section class="column-profile-overview" aria-labelledby="column-profile-overview-title">
          <div class="section-heading">
            <div><h3 id="column-profile-overview-title">字段画像总览</h3><p>点击字段名可定位预览并打开详细画像。筛选只影响总览，下载包含全部字段。</p></div>
            <div class="actions">
              <a class="button secondary" :href="`/api/demo/join/datasets/${encodeURIComponent(quality.dataset.id)}/column-profile/export.csv`" :download="`${quality.dataset.name}-字段概览.csv`">下载 CSV</a>
              <a class="button secondary" :href="`/api/demo/join/datasets/${encodeURIComponent(quality.dataset.id)}/column-profile/export.md`" :download="`${quality.dataset.name}-字段概览.md`">下载 Markdown</a>
            </div>
          </div>
          <div class="profile-overview-controls">
            <label>搜索字段
              <input v-model.trim="profileSearch" type="search" placeholder="输入字段名">
            </label>
            <label>字段类型
              <select v-model="profileKindFilter">
                <option value="all">全部类型</option>
                <option value="numeric">数值</option>
                <option value="date">日期</option>
                <option value="boolean">布尔值</option>
                <option value="text">文本</option>
                <option value="empty">空值</option>
              </select>
            </label>
            <label class="profile-null-filter"><input v-model="onlyProfilesWithNull" type="checkbox">仅看有空值</label>
          </div>
          <div class="table-scroll profile-overview-table">
            <table>
              <thead><tr><th>字段</th><th>推断类型</th><th>空值数</th><th>空值率</th><th>唯一值数</th><th>常见取值（频次）</th><th>数值范围</th></tr></thead>
              <tbody>
                <tr v-for="item in filteredProfileRows" :key="item.column">
                  <th scope="row"><button class="profile-field-link" :disabled="!!valueMappingBusy || !!columnOperationBusy" :aria-label="`定位字段 ${item.column} 并查看画像`" @click="focusPreviewColumn(item.column)">{{ item.column }}</button></th>
                  <td>{{ profileKindLabel(item.kind) }}</td>
                  <td>{{ item.null_count }}</td>
                  <td>{{ formatPercent(item.null_ratio) }}</td>
                  <td>{{ item.unique_count }}</td>
                  <td class="profile-top-values">{{ item.common_values.slice(0, 3).map(entry => `${entry.value}（${entry.count} 次）`).join('、') || '—' }}</td>
                  <td>{{ item.kind === 'numeric' ? `${item.distribution.min} 至 ${item.distribution.max}` : '—' }}</td>
                </tr>
                <tr v-if="!filteredProfileRows.length"><td colspan="7" class="hint">没有符合筛选条件的字段。</td></tr>
              </tbody>
            </table>
          </div>
        </section>

        <div class="query-presets">
          <div id="query-presets" class="section-heading">
            <div><h3>筛选方案</h3><p>按字段设置条件并保存为方案。方案按数据表分别保存，之后可重新应用并导出全部匹配记录。</p></div>
          </div>
          <p v-if="queryError" class="error" role="alert">{{ queryError }}</p>
          <div class="preset-controls">
            <label>已保存方案
              <select v-model="selectedQueryPresetId" :disabled="!!queryBusy" @change="selectQueryPreset">
                <option value="">选择方案</option>
                <option v-for="preset in queryPresets" :key="preset.id" :value="preset.id">{{ preset.name }}</option>
              </select>
            </label>
            <label>方案名称
              <input v-model.trim="queryPresetName" maxlength="80" placeholder="例如：华东高金额订单">
            </label>
          </div>
          <div v-for="(condition, index) in queryConditions" :key="index" class="query-condition">
            <label>字段
              <select v-model="condition.field" @change="resetQueryResult">
                <option value="">选择字段</option>
                <option v-for="column in quality.columns" :key="column" :value="column">{{ column }}</option>
              </select>
            </label>
            <label>条件
              <select v-model="condition.operator" @change="resetQueryResult">
                <option v-for="option in queryOperatorOptions" :key="option.value" :value="option.value">{{ option.label }}</option>
              </select>
            </label>
            <label v-if="!['empty', 'not_empty'].includes(condition.operator)">匹配值
              <input v-model="condition.value" @input="resetQueryResult" placeholder="输入匹配值">
            </label>
            <span v-else class="query-value-placeholder">无需填写匹配值</span>
            <button v-if="queryConditions.length > 1" class="remove-button" :aria-label="`删除第 ${index + 1} 条筛选条件`" @click="removeQueryCondition(index)">删除</button>
          </div>
          <div class="actions">
            <button class="text-button" :disabled="!!queryBusy" @click="addQueryCondition">添加条件</button>
            <button class="secondary" :disabled="!qualityId || !!queryBusy || !queryPresetName || !queryConditionsValid" @click="saveQueryPreset">{{ queryBusy === 'save' ? '正在保存…' : '保存为新方案' }}</button>
            <button class="secondary" :disabled="!selectedQueryPresetId || !!queryBusy || !queryPresetName" @click="renameQueryPreset">{{ queryBusy === 'rename' ? '正在重命名…' : '重命名方案' }}</button>
            <button class="remove-button" :disabled="!selectedQueryPresetId || !!queryBusy" @click="deleteQueryPreset">{{ queryBusy === 'delete' ? '正在删除…' : '删除方案' }}</button>
            <button class="primary" :disabled="!selectedQueryPresetId || !!queryBusy" @click="applyQueryPreset">{{ queryBusy === 'apply' ? '正在筛选…' : '应用方案' }}</button>
          </div>
          <p v-if="queryBusy === 'list'" class="hint" role="status">正在载入此数据表的筛选方案…</p>
          <div v-if="queryResult" class="table-scroll quality-table filtered-table">
            <div class="section-heading">
              <div><h3>筛选结果 · {{ queryResult.row_count }} 行</h3><p>显示 {{ queryResult.rows.length }} 行，导出将包含全部匹配记录。</p></div>
              <a class="button secondary" :href="queryExportUrl" :download="`${queryPresetName || '筛选结果'}.csv`">下载筛选结果 CSV</a>
            </div>
            <table>
              <thead><tr><th v-for="column in queryResult.columns" :key="column">{{ column }}</th></tr></thead>
              <tbody><tr v-for="(row, index) in queryResult.rows" :key="index"><td v-for="column in queryResult.columns" :key="column">{{ row[column] ?? '' }}</td></tr></tbody>
            </table>
            <p v-if="!queryResult.row_count" class="hint">没有记录符合当前方案，导出的 CSV 仍包含字段表头。</p>
          </div>
        </div>

        <div class="quality-details">
          <div>
            <h3>空值分布</h3>
            <ul v-if="quality.quality.missing_by_column.some(item => item.count)">
              <li v-for="item in quality.quality.missing_by_column.filter(entry => entry.count)" :key="item.column">
                {{ item.column }}：{{ item.count }} 个，示例数据行 {{ item.rows.join('、') }}
              </li>
            </ul>
            <p v-else class="hint">未发现空值。</p>
          </div>
          <div>
            <h3>重复与格式问题</h3>
            <p v-if="quality.quality.duplicate_count" class="quality-note">重复行示例：{{ quality.quality.duplicate_rows.join('、') }}</p>
            <ul v-if="quality.quality.format_issues.length">
              <li v-for="(issue, index) in quality.quality.format_issues" :key="`${issue.type}:${issue.column}:${index}`">
                {{ issue.column }}：{{ formatIssueLabel(issue.type) }}（{{ issue.count }} 条，示例数据行 {{ issue.example_rows.join('、') }}）<span v-if="issue.formats">{{ formatCounts(issue.formats) }}</span>
              </li>
            </ul>
            <p v-if="!quality.quality.duplicate_count && !quality.quality.format_issues.length" class="hint">未发现重复行或可识别的格式问题。</p>
          </div>
        </div>
        <p class="hint">{{ quality.quality.row_numbering }}。每类问题最多列出 5 个示例行。空值包括空字符串、纯空格、NA、N/A、NULL、None 和 ?。</p>

        <div class="clean-controls">
          <h3>选择清理规则</h3>
          <div class="rule-options">
            <label><input v-model="cleanRules" type="checkbox" value="remove_incomplete_rows" :disabled="!!cleanBusy || !!valueMappingBusy || !!columnOperationBusy" @change="resetCleanPreview">删除含空值的行</label>
            <label><input v-model="cleanRules" type="checkbox" value="remove_duplicate_rows" :disabled="!!cleanBusy || !!valueMappingBusy || !!columnOperationBusy" @change="resetCleanPreview">删除重复行（保留首条）</label>
            <label><input v-model="cleanRules" type="checkbox" value="trim_whitespace" :disabled="!!cleanBusy || !!valueMappingBusy || !!columnOperationBusy" @change="resetCleanPreview">去除单元格首尾空格</label>
            <label><input v-model="cleanRules" type="checkbox" value="normalize_missing_values" :disabled="!!cleanBusy || !!valueMappingBusy || !!columnOperationBusy" @change="resetCleanPreview">统一空值标记为空字符串</label>
          </div>
          <p class="hint">规则按去除空格、统一空值、删除含空值行、去重的顺序应用。日期与混合类型问题可在原始数据表中核对。</p>
          <div class="actions">
            <button class="primary" :disabled="!qualityId || cleanBusy || !!valueMappingBusy || !!columnOperationBusy" @click="previewCleaned">{{ cleanBusy === 'preview' ? '正在生成预览…' : '预览清理结果' }}</button>
            <a class="button secondary" :href="`/api/demo/join/datasets/${encodeURIComponent(quality.dataset.id)}/csv`" :download="quality.dataset.name">下载当前 CSV</a>
            <router-link class="button secondary" :to="{ path: '/data-dictionary', query: { dataset: quality.dataset.id } }">编辑字段说明</router-link>
            <button v-if="cleanedPreview" class="secondary" :disabled="!!cleanBusy || !!valueMappingBusy || !!columnOperationBusy" @click="downloadCleaned">{{ cleanBusy === 'download' ? '正在准备下载…' : '下载清理后 CSV' }}</button>
          </div>
        </div>

        <div class="table-scroll quality-table">
          <div class="section-heading">
            <div><h3>当前数据预览 · {{ quality.dataset.name }}</h3></div>
            <div class="actions">
              <router-link class="button primary" :to="{ path: '/pivot-explorer', query: { dataset_id: quality.dataset.id } }">生成透视表</router-link>
              <router-link class="button secondary" :to="{ path: '/data-dictionary', query: { dataset: quality.dataset.id } }">编辑字段说明</router-link>
            </div>
          </div>
          <p v-if="quality.truncated" class="hint">显示前 {{ quality.rows.length }} 行，共 {{ quality.row_count }} 行。下载当前 CSV 可获取全部数据。</p>
          <table>
            <thead><tr><th>数据行</th><th v-for="column in quality.columns" :key="column"><button :id="previewColumnHeaderId(column)" class="column-header" :disabled="!!valueMappingBusy || !!columnOperationBusy" :aria-label="`查看字段 ${column} 的数据画像`" :aria-pressed="profileField === column" @click="loadColumnProfile(column)">{{ column }}<span>查看画像</span></button></th></tr></thead>
            <tbody><tr v-for="(row, index) in quality.rows" :key="index"><td>{{ index + 1 }}</td><td v-for="column in quality.columns" :key="column">{{ row[column] ?? '' }}</td></tr></tbody>
          </table>
        </div>

        <section v-if="profileField" class="column-profile" aria-live="polite" aria-labelledby="profile-title">
          <div class="section-heading">
            <div><h3 id="profile-title">字段画像 · {{ profileField }}</h3><p v-if="columnProfile">{{ profileKindLabel(columnProfile.kind) }}字段 · 基于 {{ columnProfile.row_count }} 行</p></div>
            <span v-if="profileBusy" class="hint" role="status">正在计算字段画像…</span>
          </div>
          <p v-if="profileError" class="error" role="alert">{{ profileError }}</p>
          <template v-if="columnProfile">
            <div class="profile-summary">
              <article><span>非空率</span><strong>{{ formatPercent(columnProfile.non_null_rate) }}</strong><small>{{ columnProfile.non_null_count }} 个非空 · {{ columnProfile.null_count }} 个空值</small></article>
              <article><span>唯一值</span><strong>{{ columnProfile.unique_count }}</strong></article>
              <article v-if="columnProfile.distribution?.min != null"><span>最小值</span><strong>{{ columnProfile.distribution.min }}</strong></article>
              <article v-if="columnProfile.distribution?.max != null"><span>最大值</span><strong>{{ columnProfile.distribution.max }}</strong></article>
              <article v-if="columnProfile.distribution?.average != null"><span>{{ columnProfile.distribution.type === 'text_length' ? '平均文本长度' : '平均值' }}</span><strong>{{ formatNumber(columnProfile.distribution.average) }}</strong></article>
            </div>
            <div class="profile-columns">
              <div>
                <h4>取值及出现次数</h4>
                <ol v-if="valueMappingOptions.length" class="common-values">
                  <li v-for="item in valueMappingOptions" :key="`${item.value}:${item.count}`">
                    <label class="common-value-choice">
                      <input v-model="valueMappingSources" type="checkbox" :value="String(item.value)" :disabled="!!valueMappingBusy" :aria-label="`选择原值 ${item.value === '' ? '空字符串' : item.value}`" @change="resetValueMappingPreview">
                      <span>{{ item.value === '' ? '（空字符串）' : item.value }}</span>
                    </label>
                    <small>{{ item.count }} 次</small>
                  </li>
                </ol>
                <p v-else class="hint">此字段没有可映射的值。</p>
              </div>
              <div v-if="columnProfile.distribution?.common_lengths?.length">
                <h4>常见文本长度</h4>
                <ul class="distribution-buckets">
                  <li v-for="item in columnProfile.distribution.common_lengths" :key="item.length"><span>{{ item.length }} 字符</span><small>{{ item.count }} 个</small></li>
                </ul>
              </div>
            </div>
            <div class="value-mapping-controls">
              <h4>统一字段取值</h4>
                <p class="hint">选择一个或多个原值，再输入统一后的值。应用后数据表、图表、筛选和下载都会使用新值。</p>
              <label>统一后的值
                <input v-model="valueMappingTarget" :disabled="!!valueMappingBusy" maxlength="500" placeholder="例如：北京" @input="resetValueMappingPreview">
              </label>
              <div class="actions">
                <button class="secondary" :disabled="!canPreviewValueMapping || !!valueMappingBusy" @click="previewValueMapping">{{ valueMappingBusy === 'preview' ? '正在生成预览…' : '预览修改结果' }}</button>
              </div>
              <p v-if="valueMappingError" class="error" role="alert">{{ valueMappingError }}</p>
              <p v-if="valueMappingMessage" class="hint" role="status">{{ valueMappingMessage }}</p>
              <div v-if="valueMappingPreview" class="table-scroll mapping-preview">
                <div class="section-heading">
                  <div><h4>修改预览</h4><p>受影响行数：{{ valueMappingPreview.affected_rows }}</p></div>
                  <button class="primary" :disabled="!valueMappingPreview.affected_rows || !!valueMappingBusy" @click="applyValueMapping">{{ valueMappingBusy === 'apply' ? '正在应用…' : '确认并应用' }}</button>
                </div>
                <table>
                  <thead><tr><th>数据行</th><th>修改前 · {{ profileField }}</th><th>修改后 · {{ profileField }}</th></tr></thead>
                  <tbody><tr v-for="row in valueMappingPreview.preview" :key="row.row_number"><td>{{ row.row_number }}</td><td>{{ row.before?.[profileField] ?? '' }}</td><td>{{ row.after?.[profileField] ?? '' }}</td></tr></tbody>
                </table>
                <p v-if="!valueMappingPreview.preview.length" class="hint">没有符合所选原值的记录。</p>
              </div>
            </div>
            <div class="column-operation-controls">
              <h4>拆分或拼接字段</h4>
              <p class="hint">可将 {{ profileField }} 拆成多个新字段，或按选择顺序拼接多个字段。确认应用后，当前数据表、图表、筛选和 CSV 下载都会使用更新后的数据。</p>
              <label>字段操作
                <select v-model="columnOperation" :disabled="!!columnOperationBusy || !!valueMappingBusy" @change="resetColumnOperationPreview">
                  <option value="split">拆分当前字段</option>
                  <option value="merge">拼接多个字段</option>
                </select>
              </label>

              <div v-if="columnOperation === 'split'" class="operation-fields">
                <label>来源字段
                  <select v-model="splitSourceColumn" :disabled="!!columnOperationBusy || !!valueMappingBusy" @change="updateSplitColumnDefaults">
                    <option value="">选择字段</option>
                    <option v-for="column in quality.columns" :key="column" :value="column">{{ column }}</option>
                  </select>
                </label>
                <label>分隔符
                  <input v-model="splitDelimiter" :disabled="!!columnOperationBusy || !!valueMappingBusy" maxlength="100" placeholder="例如：空格或逗号" @input="resetColumnOperationPreview">
                </label>
                <label>拆分列数
                  <input v-model.number="splitColumnCount" :disabled="!!columnOperationBusy || !!valueMappingBusy" type="number" min="1" max="50" @input="resetColumnOperationPreview" @change="resizeSplitColumns">
                </label>
              </div>
              <div v-if="columnOperation === 'split'" class="new-column-fields">
                <label v-for="(name, index) in splitNewColumns" :key="index">新字段 {{ index + 1 }}
                  <input v-model="splitNewColumns[index]" :disabled="!!columnOperationBusy || !!valueMappingBusy" maxlength="100" :aria-label="`拆分结果字段 ${index + 1}`" @input="resetColumnOperationPreview">
                </label>
                <p class="hint">拆分值少于列数时，缺少的值补为空字符串；多出的内容会连同分隔符保留在最后一列。</p>
              </div>

              <div v-else class="operation-fields merge-fields">
                <fieldset :disabled="!!columnOperationBusy || !!valueMappingBusy">
                  <legend>选择拼接字段，顺序按选择先后</legend>
                  <label v-for="column in quality.columns" :key="column" class="merge-column-choice">
                    <input v-model="mergeColumns" type="checkbox" :value="column" @change="resetColumnOperationPreview">
                    {{ column }}
                  </label>
                </fieldset>
                <div v-if="mergeColumns.length" class="merge-column-order">
                  <p class="hint">拼接顺序（可调整）</p>
                  <ol aria-label="拼接字段顺序">
                    <li v-for="(column, index) in mergeColumns" :key="column">
                      <span>{{ column }}</span>
                      <button type="button" class="secondary" :disabled="index === 0 || !!columnOperationBusy || !!valueMappingBusy" :aria-label="`将字段 ${column} 上移`" @click="moveMergeColumn(index, -1)">上移</button>
                      <button type="button" class="secondary" :disabled="index === mergeColumns.length - 1 || !!columnOperationBusy || !!valueMappingBusy" :aria-label="`将字段 ${column} 下移`" @click="moveMergeColumn(index, 1)">下移</button>
                    </li>
                  </ol>
                </div>
                <p v-else class="hint">尚未选择拼接字段。</p>
                <label>连接文字
                  <input v-model="mergeSeparator" :disabled="!!columnOperationBusy || !!valueMappingBusy" maxlength="100" placeholder="例如：空格" @input="resetColumnOperationPreview">
                </label>
                <label>新字段名称
                  <input v-model="mergeNewColumn" :disabled="!!columnOperationBusy || !!valueMappingBusy" maxlength="100" placeholder="例如：姓名地址" @input="resetColumnOperationPreview">
                </label>
                <label class="inline-option"><input v-model="mergeSkipEmpty" :disabled="!!columnOperationBusy || !!valueMappingBusy" type="checkbox" @change="resetColumnOperationPreview">跳过空字段</label>
              </div>

              <div class="actions">
                <button class="secondary" :disabled="!canPreviewColumnOperation || !!columnOperationBusy || !!valueMappingBusy" @click="previewColumnOperation">{{ columnOperationBusy === 'preview' ? '正在生成预览…' : '预览字段结果' }}</button>
              </div>
              <p v-if="columnOperationError" class="error" role="alert">{{ columnOperationError }}</p>
              <p v-if="columnOperationMessage" class="hint" role="status">{{ columnOperationMessage }}</p>

              <div v-if="columnOperationPreview" class="table-scroll column-operation-preview">
                <div class="section-heading">
                  <div>
                    <h4>字段操作预览 · {{ columnOperationPreview.row_count }} 行</h4>
                    <p>以下展示真实数据样本。确认后会更新当前数据表。</p>
                  </div>
                  <button class="primary" :disabled="!!columnOperationBusy || !!valueMappingBusy" @click="applyColumnOperation">{{ columnOperationBusy === 'apply' ? '正在应用…' : '确认并应用到数据表' }}</button>
                </div>
                <p v-if="columnOperation === 'split'" class="operation-stats">{{ splitSourceColumn }}：{{ columnOperationPreview.short_row_count }} 行少于指定列数并已补空，{{ columnOperationPreview.overflow_row_count }} 行有多余内容并已保留在末列。</p>
                <template v-if="columnOperationPreview.preview.length">
                  <h5>操作前样本</h5>
                  <table>
                    <thead><tr><th>数据行</th><th v-for="column in columnOperationBeforeColumns" :key="column">{{ column }}</th></tr></thead>
                    <tbody><tr v-for="row in columnOperationPreview.preview" :key="row.row_number"><td>{{ row.row_number }}</td><td v-for="column in columnOperationBeforeColumns" :key="column">{{ row.before?.[column] ?? '' }}</td></tr></tbody>
                  </table>
                  <h5>操作后样本</h5>
                  <table>
                    <thead><tr><th>数据行</th><th v-for="column in columnOperationPreview.columns" :key="column">{{ column }}</th></tr></thead>
                    <tbody><tr v-for="row in columnOperationPreview.preview" :key="row.row_number"><td>{{ row.row_number }}</td><td v-for="column in columnOperationPreview.columns" :key="column">{{ row.after?.[column] ?? '' }}</td></tr></tbody>
                  </table>
                </template>
                <p v-else class="hint">数据表没有记录。应用后仍会添加新字段并保留表头。</p>
              </div>
            </div>
            <div class="actions profile-actions">
              <button class="secondary" @click="focusQueryField(columnProfile)">在筛选中使用此字段</button>
              <button class="secondary" @click="focusChartField(columnProfile)">在图表中使用此字段</button>
            </div>
          </template>
        </section>

        <div id="data-chart">
        <DataChartPanel
          :dataset-id="quality.dataset.id"
          :dataset-name="quality.dataset.name"
          :columns="quality.columns"
          :focus-request="chartFocusRequest"
        />
        </div>

        <GroupSummaryPanel
          :dataset-id="quality.dataset.id"
          :dataset-name="quality.dataset.name"
          :columns="summaryColumns"
        />

        <div v-if="cleanedPreview" class="table-scroll quality-table cleaned-table">
          <div class="section-heading"><div><h3>清理结果预览 · {{ cleanedPreview.row_count }} 行</h3><p>以下数据仅用于当前预览和下载，原始数据仍保留。</p></div></div>
          <p class="clean-stats">删除不完整行 {{ cleanedPreview.removed_incomplete_rows }} 行 · 删除重复行 {{ cleanedPreview.removed_duplicate_rows }} 行 · 修剪空格 {{ cleanedPreview.trimmed_cells }} 个 · 规范空值 {{ cleanedPreview.normalized_missing_cells }} 个</p>
          <p class="hint">清理后有 {{ cleanedPreview.quality.missing_cells }} 个空值单元格、{{ cleanedPreview.quality.duplicate_count }} 条重复行和 {{ cleanedPreview.quality.format_issues.length }} 组格式问题。</p>
          <p v-if="cleanedPreview.truncated" class="hint">显示前 {{ cleanedPreview.rows.length }} 行，共 {{ cleanedPreview.row_count }} 行。下载文件包含全部清理后数据。</p>
          <table>
            <thead><tr><th v-for="column in cleanedPreview.columns" :key="column">{{ column }}</th></tr></thead>
            <tbody><tr v-for="(row, index) in cleanedPreview.rows" :key="index"><td v-for="column in cleanedPreview.columns" :key="column">{{ row[column] ?? '' }}</td></tr></tbody>
          </table>
          <p v-if="!cleanedPreview.row_count" class="hint">所选规则应用后没有数据行，下载文件包含表头。</p>
        </div>
      </template>
    </section>

    <section class="panel">
      <h2>关联设置</h2>
      <div class="selection-grid">
        <label>左表
          <select v-model="leftId" @change="resetPreview">
            <option value="">选择数据表</option>
            <option v-for="dataset in datasets" :key="dataset.id" :value="dataset.id">{{ dataset.name }} · {{ dataset.row_count }} 行</option>
          </select>
        </label>
        <label>右表
          <select v-model="rightId" @change="resetPreview">
            <option value="">选择数据表</option>
            <option v-for="dataset in datasets" :key="dataset.id" :value="dataset.id">{{ dataset.name }} · {{ dataset.row_count }} 行</option>
          </select>
        </label>
        <label>关联方式
          <select v-model="joinType" @change="resetPreview"><option value="left">左连接</option><option value="inner">内连接</option></select>
        </label>
      </div>

      <template v-if="leftDataset && rightDataset">
        <div class="selection-grid join-preset-controls">
          <label>左表筛选方案
            <select v-model="joinPresetSelections[leftId]" @change="resetPreview">
              <option value="">不筛选</option>
              <option v-for="preset in joinPresetOptions[leftId] || []" :key="preset.id" :value="preset.id">{{ preset.name }}</option>
            </select>
          </label>
          <label>右表筛选方案
            <select v-model="joinPresetSelections[rightId]" @change="resetPreview">
              <option value="">不筛选</option>
              <option v-for="preset in joinPresetOptions[rightId] || []" :key="preset.id" :value="preset.id">{{ preset.name }}</option>
            </select>
          </label>
        </div>
        <p class="hint">筛选在关联前应用，明细、汇总和导出沿用同一方案；也可在上方保存并应用筛选方案。</p>
        <p v-if="joinPresetErrors[leftId] || joinPresetErrors[rightId]" class="error" role="alert">{{ joinPresetErrors[leftId] || joinPresetErrors[rightId] }}</p>
      </template>

      <div v-if="leftDataset && rightDataset" class="key-section">
        <div class="section-heading"><div><h3>关联字段</h3><p>每行是一组等值条件；全部字段都相同时才匹配。字段旁显示两侧样例值。</p></div><button class="text-button" :disabled="!canAddKey" @click="addKeyPair">添加字段</button></div>
        <div v-for="(pair, index) in keyPairs" :key="index" class="key-row">
          <label>左表字段
            <select v-model="pair.left" @change="resetPreview"><option value="">选择字段</option><option v-for="column in leftDataset.columns" :key="column" :value="column">{{ fieldLabel(leftId, column) }}</option></select>
          </label>
          <span class="equals">等于</span>
          <label>右表字段
            <select v-model="pair.right" @change="resetPreview"><option value="">选择字段</option><option v-for="column in rightDataset.columns" :key="column" :value="column">{{ fieldLabel(rightId, column) }}</option></select>
          </label>
          <button v-if="keyPairs.length > 1" class="remove-button" :aria-label="`删除第 ${index + 1} 组关联字段`" @click="removeKeyPair(index)">删除</button>
        </div>
      </div>

      <div v-if="leftDataset && rightDataset" class="output-fields">
        <div class="section-heading"><div><h3>输出字段</h3><p>默认保留两侧全部字段，可取消不需要的列；同名字段会加上左右表后缀，可在下方自定义。</p></div><button class="text-button" @click="selectAllFields">全选</button></div>
        <div class="field-columns">
          <fieldset><legend>左表 · {{ leftDataset.name }}</legend><label v-for="column in leftDataset.columns" :key="`left:${column}`" class="field-option"><input v-model="selectedOutputFields" type="checkbox" :value="fieldId('left', column)" @change="resetPreview"><span>{{ fieldLabel(leftId, column) }}</span></label></fieldset>
          <fieldset><legend>右表 · {{ rightDataset.name }}</legend><label v-for="column in rightDataset.columns" :key="`right:${column}`" class="field-option"><input v-model="selectedOutputFields" type="checkbox" :value="fieldId('right', column)" @change="resetPreview"><span>{{ fieldLabel(rightId, column) }}</span></label></fieldset>
        </div>
        <p class="hint">已选择 {{ selectedOutputFields.length }} 个输出字段。</p>
      </div>

      <details v-if="leftDataset && rightDataset" class="suffix-controls">
        <summary>同名字段后缀</summary>
        <div class="selection-grid">
          <label>左表后缀<input v-model="suffixes.left" @input="resetPreview" maxlength="20"></label>
          <label>右表后缀<input v-model="suffixes.right" @input="resetPreview" maxlength="20"></label>
        </div>
        <p class="hint">仅当两张表都包含同名字段时，才会添加后缀。</p>
      </details>

      <div v-if="leftDataset && rightDataset" class="join-result-controls">
        <div class="selection-grid">
          <label>结果模式
            <select v-model="resultMode">
              <option value="detail">关联明细</option>
              <option value="summary">指标汇总</option>
            </select>
          </label>
          <template v-if="resultMode === 'summary'">
            <label>分组字段
              <select v-model="summaryGroupColumn" aria-label="汇总分组字段">
                <option value="">选择分组字段</option>
                <option v-for="field in selectedSummaryFields" :key="field.id" :value="field.alias" :disabled="['金额合计', '记录数'].includes(field.alias)">{{ field.alias }} · {{ field.side === 'left' ? '左表' : '右表' }}</option>
              </select>
            </label>
            <label>求和字段
              <select v-model="summaryValueColumn" aria-label="汇总求和字段">
                <option value="">选择数值字段</option>
                <option v-for="field in selectedSummaryFields" :key="field.id" :value="field.alias">{{ field.alias }} · {{ field.side === 'left' ? '左表' : '右表' }}</option>
              </select>
            </label>
          </template>
        </div>
        <template v-if="resultMode === 'summary'">
          <p class="hint">从已勾选的输出字段中选择 1 个分组字段和 1 个数值字段，输出「金额合计」与「记录数」。数值字段须为可求和的数字。</p>
          <p class="hint"><code>COUNT(*)</code> 统计关联结果行数，不是去重订单数；一对多关联可能使同一订单计入多行。</p>
          <p v-if="summaryValidationMessage" class="hint" role="status">{{ summaryValidationMessage }}</p>
        </template>
      </div>

      <button class="primary" :disabled="!!busy || !canPreview || !selectedOutputFields.length || !!summaryValidationMessage" @click="previewJoin">{{ busy === 'preview' ? '正在计算预览…' : '预览关联结果' }}</button>

      <section v-if="leftDataset && rightDataset" class="fanout-panel" aria-labelledby="fanout-title">
        <div class="section-heading">
          <div><h3 id="fanout-title">关联扇出分析</h3><p>选择一侧的数值字段，检查关联前后的行数与数值总和、匹配倍数和重复键。</p></div>
        </div>
        <div class="fanout-controls">
          <label>数值来源表
            <select v-model="fanoutMeasureSide" :disabled="fanoutColumnsBusy || !!busy || !!fanoutBusy" @change="selectFanoutMeasureSide">
              <option value="left">左表 · {{ leftDataset.name }}</option>
              <option value="right">右表 · {{ rightDataset.name }}</option>
            </select>
          </label>
          <label>数值字段
            <select v-model="fanoutMeasureColumn" :disabled="fanoutColumnsBusy || !!busy || !!fanoutBusy" @change="resetFanoutResult">
              <option value="">选择数值字段</option>
              <option v-for="column in fanoutNumericColumns" :key="column.name" :value="column.name">{{ fieldLabel(fanoutMeasureDatasetId, column.name) }}</option>
            </select>
          </label>
          <button class="primary" :disabled="!!busy || !!fanoutBusy || !canPreview || !fanoutMeasureColumn || fanoutColumnsBusy || hasJoinQueryPresets" @click="previewFanout">{{ fanoutBusy ? '正在分析…' : '分析关联扇出' }}</button>
        </div>
        <p v-if="hasJoinQueryPresets" class="hint">扇出分析暂不支持筛选方案；请先将左右表筛选方案设为「不筛选」。汇总模式不影响扇出分析。</p>
        <p v-if="fanoutColumnsBusy" class="hint" role="status">正在识别数值字段…</p>
        <p v-else-if="fanoutColumnsError" class="error" role="alert">{{ fanoutColumnsError }}</p>
        <p v-else-if="!fanoutNumericColumns.length" class="hint">所选来源表没有可用于求和的数值字段。</p>
        <p v-else class="hint">将汇总 {{ fanoutMeasureSide === 'left' ? '左表' : '右表' }}字段 {{ fanoutMeasureColumn }}；关联方式和字段条件沿用上方设置。</p>
        <p v-if="fanoutError" class="error" role="alert">{{ fanoutError }}</p>

        <template v-if="fanoutResult">
          <div class="fanout-summary" aria-label="关联前后行数与数值总和">
            <article>
              <span>关联前 · 左表</span>
              <strong>{{ fanoutMetric(fanoutResult.left?.row_count) }} 行</strong>
              <small>数值总和 {{ fanoutMetric(fanoutResult.left?.sum) }}</small>
            </article>
            <article>
              <span>关联前 · 右表</span>
              <strong>{{ fanoutMetric(fanoutResult.right?.row_count) }} 行</strong>
              <small>数值总和 {{ fanoutMetric(fanoutResult.right?.sum) }}</small>
            </article>
            <article>
              <span>关联后 · 结果</span>
              <strong>{{ fanoutMetric(fanoutResult.joined?.row_count) }} 行</strong>
              <small>数值总和 {{ fanoutMetric(fanoutResult.joined?.sum) }}</small>
            </article>
          </div>
          <p class="hint">数值字段为 {{ fanoutMeasureSide === 'left' ? leftDataset.name : rightDataset.name }}.{{ fanoutMeasureColumn }}。</p>

          <section class="fanout-results" aria-labelledby="fanout-distribution-title">
            <h4 id="fanout-distribution-title">匹配倍数分布</h4>
            <div v-if="fanoutResult.match_count_distribution?.length" class="table-scroll">
              <table>
                <thead><tr><th>每条左表记录匹配的右表行数</th><th>左表记录数</th></tr></thead>
                <tbody><tr v-for="(item, index) in fanoutResult.match_count_distribution" :key="`${item.matches}:${index}`"><td>{{ item.matches }}</td><td>{{ item.left_rows }}</td></tr></tbody>
              </table>
            </div>
            <p v-else class="hint">当前关联没有可显示的匹配倍数分布。</p>
          </section>

          <section class="fanout-results" aria-labelledby="fanout-duplicates-title">
            <h4 id="fanout-duplicates-title">重复关联键</h4>
            <div v-if="fanoutResult.duplicate_keys?.length" class="table-scroll">
              <table>
                <thead><tr><th>关联键值</th><th>左表记录数</th><th>右表记录数</th><th>展开结果行数</th></tr></thead>
                <tbody><tr v-for="(item, index) in fanoutResult.duplicate_keys" :key="index"><td class="fanout-key">{{ keyLabel(item.key) }}</td><td>{{ item.left_count }}</td><td>{{ item.right_count }}</td><td>{{ item.output_rows }}</td></tr></tbody>
              </table>
            </div>
            <p v-else class="hint">没有重复关联键。</p>
          </section>

          <section class="fanout-results verification-sql" aria-labelledby="fanout-sql-title">
            <h4 id="fanout-sql-title">SELECT 验证 SQL</h4>
            <pre v-if="fanoutResult.verification_sql">{{ fanoutResult.verification_sql }}</pre>
            <p v-else class="hint">接口未返回验证 SQL。</p>
          </section>
        </template>
      </section>
    </section>

    <p v-if="error" class="error" role="alert">{{ error }}</p>

    <template v-if="preview">
      <section class="summary-grid" aria-label="关联数量统计">
        <article><span>输入行数</span><strong>{{ leftDataset.row_count }} + {{ rightDataset.row_count }}</strong><small>{{ leftDataset.name }} / {{ rightDataset.name }}</small></article>
        <article><span>匹配行数</span><strong>{{ preview.stats.matched_left_rows }} / {{ preview.stats.matched_right_rows }}</strong><small>{{ leftDataset.name }} / {{ rightDataset.name }}</small></article>
        <article><span>未匹配行数</span><strong>{{ preview.stats.unmatched_left_rows }} / {{ preview.stats.unmatched_right_rows }}</strong><small>{{ leftDataset.name }} / {{ rightDataset.name }}</small></article>
        <article><span>输出行数</span><strong>{{ preview.stats.output_row_count }}</strong><small>{{ preview.stats.left_duplicate_key_groups + preview.stats.right_duplicate_key_groups }} 组重复键</small></article>
      </section>

      <section class="panel unmatched-panel">
        <h2>未匹配数据</h2>
        <p>左连接会保留左表未匹配行；右表未匹配行不会进入左连接结果。示例显示原 CSV 行号和字段值。</p>
        <div class="example-columns">
          <div><h3>左表 · {{ preview.stats.unmatched_left_rows }} 行未匹配</h3><pre>{{ formatRows(preview.unmatched_left_examples || []) || '左表没有未匹配行。' }}</pre></div>
          <div><h3>右表 · {{ preview.stats.unmatched_right_rows }} 行未匹配</h3><pre>{{ formatRows(preview.unmatched_right_examples || []) || '右表没有未匹配行。' }}</pre></div>
        </div>
      </section>

      <section class="panel expansion-panel">
        <h2>重复键展开</h2>
        <p>{{ preview.stats.expanded_left_rows }} 行左表数据匹配到多行右表数据；重复匹配额外产生 {{ preview.stats.extra_output_rows_from_duplicates }} 行结果，共有 {{ preview.stats.many_to_many_key_groups }} 组多对多关联键。</p>
        <p class="hint">关联字段为空的记录视为未匹配：左表 {{ preview.stats.missing_left_key_rows }} 行，右表 {{ preview.stats.missing_right_key_rows }} 行。</p>
        <div v-if="preview.expansion_examples.length" class="expansion-list">
          <article v-for="(example, index) in preview.expansion_examples" :key="index" class="expansion-example">
            <h3>关联键：{{ keyLabel(example.key) }}</h3>
            <div class="example-columns">
              <div><h4>左表源行 · {{ example.left_count }}</h4><pre>{{ formatRows(example.left_rows) }}</pre></div>
              <div><h4>右表源行 · {{ example.right_count }}</h4><pre>{{ formatRows(example.right_rows) }}</pre></div>
            </div>
            <p>该关联键展开为 {{ example.output_row_count }} 行结果。</p>
            <details><summary>查看展开后的关联行</summary><pre class="joined-example-rows">{{ formatRows(example.joined_rows) }}</pre></details>
          </article>
        </div>
        <p v-else class="hint">当前关联字段没有产生一对多展开。</p>
      </section>

      <section class="panel preview-panel">
        <div class="section-heading"><div><h2>关联结果预览</h2><p>当前显示 {{ previewRows.length }} 行，共 {{ preview.stats.output_row_count }} 行；重复键对应的每组匹配都会展开为独立结果行。</p></div></div>
        <div class="table-scroll"><table>
          <thead><tr><th v-for="column in preview.columns" :key="column">{{ column }}</th></tr></thead>
          <tbody><tr v-for="(row, index) in previewRows" :key="index"><td v-for="column in preview.columns" :key="column">{{ row[column] ?? '' }}</td></tr></tbody>
        </table></div>
      </section>

      <section class="panel export-panel">
        <h2>导出结果</h2>
        <p>CSV 将包含全部 {{ preview.stats.output_row_count }} 行。也可下载当前关联配置对应的标准建模输入 JSON、字段字典 Markdown 和可执行 SQLite SQL。数据表名使用已导入 CSV 文件名（不含 .csv）。</p>
        <details><summary>查看可执行 SQL</summary><pre class="executed-sql">{{ preview.sql }}</pre></details>
        <label class="export-name">输出数据表名称<input v-model.trim="saveName" maxlength="100" placeholder="orders_customers_joined"></label>
        <div class="actions">
          <button class="secondary" :disabled="!!busy" @click="downloadCsv">{{ busy === 'csv' ? '正在生成 CSV…' : '下载完整合并 CSV' }}</button>
          <button class="secondary" :disabled="!!busy" @click="executeSql">{{ busy === 'execute' ? '正在执行 SQL…' : '执行 SQL 并查看结果' }}</button>
          <button class="primary" :disabled="!!busy" @click="downloadSql">{{ busy === 'sql' ? '正在生成 SQL…' : '下载可执行 SQL' }}</button>
          <button class="secondary" :disabled="!!busy" @click="downloadModelInput">{{ busy === 'model-json' ? '正在生成建模输入…' : '下载建模输入 JSON' }}</button>
          <button class="secondary" :disabled="!!busy" @click="downloadFieldDictionary">{{ busy === 'dictionary' ? '正在生成字段字典…' : '下载字段字典 Markdown' }}</button>
          <button class="secondary" :disabled="!!busy || !saveName" @click="saveJoin">{{ busy === 'save' ? '正在保存…' : '保存到数据表' }}</button>
        </div>
        <p v-if="exportMessage" class="hint" role="status">{{ exportMessage }}</p>
      </section>

      <section v-if="execution" class="panel execution-panel">
        <div class="section-heading">
          <div><h2>SQL 实际执行结果</h2><p>已使用已导入 CSV 数据在服务端执行生成的 SQL。</p></div>
          <strong role="status">{{ execution.stats.output_row_count }} 行</strong>
        </div>
        <p v-if="execution.truncated" class="hint">下表显示前 {{ execution.rows.length }} 行；完整 {{ execution.stats.output_row_count }} 行可下载为 CSV。</p>
        <div class="table-scroll"><table>
          <thead><tr><th v-for="column in execution.columns" :key="column">{{ column }}</th></tr></thead>
          <tbody><tr v-for="(row, index) in execution.rows" :key="index"><td v-for="column in execution.columns" :key="column">{{ row[column] ?? '' }}</td></tr></tbody>
        </table></div>
        <details><summary>查看已执行 SQL</summary><pre class="executed-sql">{{ execution.sql }}</pre></details>
      </section>

      <section v-if="savedDataset" class="panel save-panel">
        <h2>已生成合并数据表</h2>
        <div v-if="savedDataset" class="saved-result" role="status">
          <p><strong>{{ savedDataset.name }}</strong> · {{ savedDataset.row_count }} 行 · {{ savedDataset.columns.length }} 列</p>
          <div class="actions">
            <a class="button secondary" :href="`/api/demo/join/datasets/${encodeURIComponent(savedDataset.id)}/csv`" :download="savedDataset.name">下载合并 CSV</a>
            <button class="primary" @click="openModeling">在建模工作台中打开</button>
          </div>
        </div>
      </section>
    </template>
  </main>
</template>

<script setup>
import { computed, nextTick, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import DataChartPanel from '../components/DataChartPanel.vue'
import GroupSummaryPanel from '../components/GroupSummaryPanel.vue'

const route = useRoute()
const router = useRouter()
const datasets = ref([])
const leftId = ref('')
const rightId = ref('')
const joinType = ref('left')
const resultMode = ref('detail')
const summaryGroupColumn = ref('')
const summaryValueColumn = ref('')
const joinPresetSelections = reactive({})
const joinPresetOptions = reactive({})
const joinPresetErrors = reactive({})
const joinPresetVersions = new Map()
const fanoutMeasureSide = ref('left')
const fanoutMeasureColumn = ref('')
const fanoutColumnMetadata = ref([])
const fanoutColumnsBusy = ref(false)
const fanoutColumnsError = ref('')
const fanoutResult = ref(null)
const fanoutBusy = ref(false)
const fanoutError = ref('')
const keyPairs = ref([{left: '', right: ''}])
const suffixes = reactive({left: '_left', right: '_right'})
const preview = ref(null)
const execution = ref(null)
const savedDataset = ref(null)
const saveName = ref('')
const busy = ref('')
const uploading = ref('')
const error = ref('')
const selectedOutputFields = ref([])
const exportMessage = ref('')
const qualityId = ref('')
const quality = ref(null)
const qualityColumnMetadata = ref([])
const qualityBusy = ref(false)
const qualityError = ref('')
const profileSearch = ref('')
const profileKindFilter = ref('all')
const onlyProfilesWithNull = ref(false)
const queryPresets = ref([])
const selectedQueryPresetId = ref('')
const queryPresetName = ref('')
const queryConditions = ref([{field: '', operator: 'eq', value: ''}])
const queryResult = ref(null)
const queryBusy = ref('')
const queryError = ref('')
const cleanRules = ref([])
const cleanedPreview = ref(null)
const cleanBusy = ref('')
const profileField = ref('')
const columnProfile = ref(null)
const profileBusy = ref(false)
const profileError = ref('')
const valueMappingOptions = ref([])
const valueMappingSources = ref([])
const valueMappingTarget = ref('')
const valueMappingPreview = ref(null)
const valueMappingBusy = ref('')
const valueMappingError = ref('')
const valueMappingMessage = ref('')
const columnOperation = ref('split')
const splitSourceColumn = ref('')
const splitDelimiter = ref(',')
const splitColumnCount = ref(2)
const splitNewColumns = ref(['', ''])
const mergeColumns = ref([])
const mergeSeparator = ref(' ')
const mergeNewColumn = ref('')
const mergeSkipEmpty = ref(true)
const columnOperationPreview = ref(null)
const columnOperationBusy = ref('')
const columnOperationError = ref('')
const columnOperationMessage = ref('')
const chartFocusRequest = reactive({field: '', kind: '', version: 0})
let qualityVersion = 0
let queryPresetsVersion = 0
let resultVersion = 0
let columnProfileVersion = 0
let valueMappingVersion = 0
let columnOperationVersion = 0
let fanoutColumnsVersion = 0
let fanoutVersion = 0

const queryOperatorOptions = [
  {value: 'eq', label: '等于'},
  {value: 'ne', label: '不等于'},
  {value: 'contains', label: '包含'},
  {value: 'gt', label: '大于'},
  {value: 'gte', label: '大于等于'},
  {value: 'lt', label: '小于'},
  {value: 'lte', label: '小于等于'},
  {value: 'empty', label: '为空'},
  {value: 'not_empty', label: '不为空'},
]

const leftDataset = computed(() => datasets.value.find(dataset => dataset.id === leftId.value))
const rightDataset = computed(() => datasets.value.find(dataset => dataset.id === rightId.value))
const selectedSummaryFields = computed(() => {
  const leftColumns = leftDataset.value?.columns || []
  const rightColumns = rightDataset.value?.columns || []
  const leftNames = new Set(leftColumns.map(caseFoldColumnName))
  const rightNames = new Set(rightColumns.map(caseFoldColumnName))
  const usedNames = new Set()
  const fields = []
  for (const [side, columns] of [['left', leftColumns], ['right', rightColumns]]) {
    for (const column of columns) {
      const nameKey = caseFoldColumnName(column)
      const base = leftNames.has(nameKey) && rightNames.has(nameKey) ? column + suffixes[side] : column
      let alias = base
      let index = 2
      while (usedNames.has(caseFoldColumnName(alias))) alias = `${base}_${index++}`
      usedNames.add(caseFoldColumnName(alias))
      fields.push({id: fieldId(side, column), side, alias})
    }
  }
  const selected = new Set(selectedOutputFields.value)
  return fields.filter(field => selected.has(field.id))
})
const summaryValidationMessage = computed(() => {
  if (resultMode.value !== 'summary') return ''
  if (!summaryGroupColumn.value || !summaryValueColumn.value) return '请选择分组字段和求和字段后再预览。'
  if (summaryGroupColumn.value === summaryValueColumn.value) return '分组字段和求和字段不能相同。'
  if (['金额合计', '记录数'].includes(summaryGroupColumn.value)) return '分组字段不能与「金额合计」或「记录数」同名。'
  const aliases = new Set(selectedSummaryFields.value.map(field => field.alias))
  return aliases.has(summaryGroupColumn.value) && aliases.has(summaryValueColumn.value)
    ? '' : '汇总字段已发生变化，请重新选择。'
})
const hasJoinQueryPresets = computed(() => Boolean(joinPresetSelections[leftId.value] || joinPresetSelections[rightId.value]))
const fanoutMeasureDatasetId = computed(() => fanoutMeasureSide.value === 'left' ? leftId.value : rightId.value)
const fanoutNumericColumns = computed(() => fanoutColumnMetadata.value.filter(column => column.numeric))
const previewRows = computed(() => preview.value?.preview_rows ?? preview.value?.rows ?? [])
const queryConditionsValid = computed(() => queryConditions.value.length > 0 && queryConditions.value.every(condition => (
  condition.field && condition.operator && (['empty', 'not_empty'].includes(condition.operator) || condition.value.trim())
)))
const queryExportUrl = computed(() => `/api/demo/join/datasets/${encodeURIComponent(qualityId.value)}/query-presets/${encodeURIComponent(selectedQueryPresetId.value)}/export.csv`)
const filteredProfileRows = computed(() => {
  const search = profileSearch.value.trim().toLocaleLowerCase()
  return (quality.value?.profiles || []).filter(profile => (
    profile.column.toLocaleLowerCase().includes(search) &&
    (profileKindFilter.value === 'all' || profile.kind === profileKindFilter.value) &&
    (!onlyProfilesWithNull.value || profile.null_count > 0)
  ))
})
const summaryColumns = computed(() => qualityColumnMetadata.value.length
  ? qualityColumnMetadata.value
  : quality.value?.columns || [])
const canPreviewValueMapping = computed(() => Boolean(
  qualityId.value && profileField.value && valueMappingSources.value.length && valueMappingTarget.value.trim() && !cleanBusy.value
))
const canPreviewColumnOperation = computed(() => {
  if (!qualityId.value || !profileField.value || cleanBusy.value) return false
  if (columnOperation.value === 'split') {
    return Boolean(
      quality.value?.columns.includes(splitSourceColumn.value) && splitDelimiter.value &&
      Number.isInteger(splitColumnCount.value) && splitColumnCount.value > 0 && splitColumnCount.value <= 50 &&
      splitNewColumns.value.length === splitColumnCount.value &&
      splitNewColumns.value.every(name => name.trim())
    )
  }
  return Boolean(
    mergeColumns.value.length >= 2 && mergeNewColumn.value.trim() &&
    mergeColumns.value.every(column => quality.value?.columns.includes(column))
  )
})
const columnOperationBeforeColumns = computed(() => Object.keys(
  columnOperationPreview.value?.preview?.[0]?.before || {}
))
const canAddKey = computed(() => keyPairs.value.every(pair => pair.left && pair.right))
const canPreview = computed(() => Boolean(
  leftDataset.value && rightDataset.value && leftId.value !== rightId.value &&
  keyPairs.value.length && keyPairs.value.every(pair => pair.left && pair.right) &&
  new Set(keyPairs.value.map(pair => pair.left)).size === keyPairs.value.length &&
  new Set(keyPairs.value.map(pair => pair.right)).size === keyPairs.value.length
))

watch(() => [route.query.left_id, route.query.right_id], async () => {
  await loadDatasets()
  const requestedLeft = typeof route.query.left_id === 'string' ? route.query.left_id : ''
  const requestedRight = typeof route.query.right_id === 'string' ? route.query.right_id : ''
  leftId.value = datasets.value.some(dataset => dataset.id === requestedLeft) ? requestedLeft : ''
  rightId.value = datasets.value.some(dataset => dataset.id === requestedRight) ? requestedRight : ''
}, {immediate: true})

watch([leftId, rightId], () => {
  keyPairs.value = [{
    left: leftDataset.value?.columns.find(column => rightDataset.value?.columns.includes(column)) || '',
    right: leftDataset.value?.columns.find(column => rightDataset.value?.columns.includes(column)) || '',
  }]
  saveName.value = leftDataset.value && rightDataset.value
    ? `${safeName(leftDataset.value.name)}_${safeName(rightDataset.value.name)}_joined`
    : ''
  selectedOutputFields.value = leftDataset.value && rightDataset.value
    ? [...leftDataset.value.columns.map(column => fieldId('left', column)), ...rightDataset.value.columns.map(column => fieldId('right', column))]
    : []
  summaryGroupColumn.value = ''
  summaryValueColumn.value = ''
  void loadJoinQueryPresets(leftId.value)
  if (rightId.value !== leftId.value) void loadJoinQueryPresets(rightId.value)
  resetPreview()
})

watch(joinType, resetPreview)
watch([resultMode, summaryGroupColumn, summaryValueColumn], resetPreview)
watch(selectedSummaryFields, fields => {
  const aliases = new Set(fields.map(field => field.alias))
  if (!aliases.has(summaryGroupColumn.value)) summaryGroupColumn.value = ''
  if (!aliases.has(summaryValueColumn.value)) summaryValueColumn.value = ''
  resetPreview()
})
watch(() => [joinPresetSelections[leftId.value], joinPresetSelections[rightId.value]], resetPreview)
watch(fanoutMeasureDatasetId, loadFanoutColumns, {immediate: true})

watch(qualityId, loadQuality)

function safeName(value) {
  return value.toLowerCase().replace(/[^a-z0-9_]+/g, '_').replace(/^_+|_+$/g, '') || 'dataset'
}

async function requestJson(path, options) {
  const response = await fetch(path, options)
  const result = await response.json().catch(() => null)
  if (!response.ok) throw new Error(result?.detail || `请求失败（HTTP ${response.status}）`)
  return result
}

function fieldId(side, column) {
  return `${side}::${column}`
}

function caseFoldColumnName(value) {
  return Array.from(value, character => character === 'ı' ? character : character.toUpperCase().toLowerCase())
    .join('').replace(/ß/g, 'ss')
}

function fieldLabel(datasetId, column) {
  const dataset = datasets.value.find(item => item.id === datasetId)
  const examples = (dataset?.sample_rows || []).map(row => row?.[column]).filter(value => value != null && String(value).trim() !== '')
  const sampleText = [...new Set(examples.map(value => String(value)))].slice(0, 3).join('、')
  return sampleText ? `${column}（示例：${sampleText}）` : column
}

function fanoutMetric(value) {
  if (value == null) return '—'
  return typeof value === 'number' ? value.toLocaleString() : String(value)
}

function resetFanoutResult() {
  fanoutVersion++
  fanoutResult.value = null
  fanoutError.value = ''
  fanoutBusy.value = false
}

function selectFanoutMeasureSide() {
  fanoutMeasureColumn.value = ''
  resetFanoutResult()
}

async function loadFanoutColumns(datasetId) {
  const version = ++fanoutColumnsVersion
  fanoutColumnMetadata.value = []
  fanoutMeasureColumn.value = ''
  fanoutColumnsError.value = ''
  resetFanoutResult()
  if (!datasetId) {
    fanoutColumnsBusy.value = false
    return
  }

  fanoutColumnsBusy.value = true
  try {
    const metadata = await requestJson(`/api/demo/pivot/datasets/${encodeURIComponent(datasetId)}/columns`)
    if (version === fanoutColumnsVersion && datasetId === fanoutMeasureDatasetId.value) {
      fanoutColumnMetadata.value = metadata.columns || []
    }
  } catch (exception) {
    if (version === fanoutColumnsVersion && datasetId === fanoutMeasureDatasetId.value) {
      fanoutColumnsError.value = exception.message || '无法识别数值字段。'
    }
  } finally {
    if (version === fanoutColumnsVersion) fanoutColumnsBusy.value = false
  }
}

async function previewFanout() {
  if (!canPreview.value || !fanoutMeasureColumn.value || busy.value || fanoutBusy.value || hasJoinQueryPresets.value) return
  const version = ++fanoutVersion
  fanoutBusy.value = true
  fanoutError.value = ''
  fanoutResult.value = null
  const payload = {
    ...requestPayload(false),
    measure_side: fanoutMeasureSide.value,
    measure_column: fanoutMeasureColumn.value,
  }
  try {
    const result = await requestJson('/api/demo/join/fanout', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(payload),
    })
    if (version === fanoutVersion) fanoutResult.value = result
  } catch (exception) {
    if (version === fanoutVersion) fanoutError.value = exception.message || '关联扇出分析失败。'
  } finally {
    if (version === fanoutVersion) fanoutBusy.value = false
  }
}

function selectAllFields() {
  if (!leftDataset.value || !rightDataset.value) return
  selectedOutputFields.value = [
    ...leftDataset.value.columns.map(column => fieldId('left', column)),
    ...rightDataset.value.columns.map(column => fieldId('right', column)),
  ]
  resetPreview()
}

function outputColumns() {
  return selectedOutputFields.value.map(value => {
    const separator = value.indexOf('::')
    return {side: value.slice(0, separator), column: value.slice(separator + 2)}
  })
}

function syncJoinQueryPresets(datasetId, presets) {
  joinPresetVersions.set(datasetId, (joinPresetVersions.get(datasetId) || 0) + 1)
  joinPresetOptions[datasetId] = [...presets]
  if (!presets.some(preset => preset.id === joinPresetSelections[datasetId])) joinPresetSelections[datasetId] = ''
}

async function loadJoinQueryPresets(datasetId) {
  if (!datasetId) return
  const version = (joinPresetVersions.get(datasetId) || 0) + 1
  joinPresetVersions.set(datasetId, version)
  if (!joinPresetSelections[datasetId]) joinPresetSelections[datasetId] = ''
  joinPresetErrors[datasetId] = ''
  try {
    const result = await requestJson(`/api/demo/join/datasets/${encodeURIComponent(datasetId)}/query-presets`)
    if (version === joinPresetVersions.get(datasetId)) syncJoinQueryPresets(datasetId, result.presets || [])
  } catch (exception) {
    if (version === joinPresetVersions.get(datasetId)) joinPresetErrors[datasetId] = exception.message || '无法载入筛选方案。'
  }
}

async function loadDatasets() {
  try {
    const result = await requestJson('/api/demo/join/datasets')
    datasets.value = result.datasets || []
    return true
  } catch (exception) {
    error.value = exception.message
    return false
  }
}

async function loadExamples() {
  error.value = ''
  busy.value = 'examples'
  try {
    const result = await requestJson('/api/demo/join/examples')
    await loadDatasets()
    leftId.value = result.customers.id
    rightId.value = result.orders.id
    await nextTick()
    keyPairs.value = [
      {left: 'tenant_id', right: 'tenant_id'},
      {left: 'customer_id', right: 'customer_id'},
    ]
  } catch (exception) {
    error.value = exception.message
  } finally {
    busy.value = ''
  }
}

async function uploadFiles(event) {
  const selected = [...event.target.files]
  event.target.value = ''
  if (!selected.length) return
  error.value = ''
  busy.value = 'upload'
  let latestDatasetId = ''
  let uploadError = ''
  try {
    for (const file of selected) {
      if (!file.name.toLowerCase().endsWith('.csv')) throw new Error('只能导入 CSV 文件。')
      const csvText = new TextDecoder('utf-8', {fatal: true}).decode(await file.arrayBuffer())
      uploading.value = file.name
      const uploaded = await requestJson('/api/demo/join/datasets', {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({name: file.name.replace(/\.csv$/i, ''), csv_text: csvText}),
      })
      latestDatasetId = uploaded.dataset.id
    }
  } catch (exception) {
    uploadError = exception.message || 'CSV 文件导入失败。'
  } finally {
    let datasetsLoaded = true
    if (latestDatasetId) {
      datasetsLoaded = await loadDatasets()
      if (datasetsLoaded) qualityId.value = latestDatasetId
    }
    if (uploadError) {
      const refreshError = datasetsLoaded ? '' : error.value
      error.value = refreshError ? `${uploadError} ${refreshError}` : uploadError
    }
    busy.value = ''
    uploading.value = ''
  }
}

async function loadQuality() {
  const version = ++qualityVersion
  columnProfileVersion++
  profileSearch.value = ''
  profileKindFilter.value = 'all'
  onlyProfilesWithNull.value = false
  resetColumnOperation()
  chartFocusRequest.field = ''
  chartFocusRequest.kind = ''
  chartFocusRequest.version++
  quality.value = null
  qualityColumnMetadata.value = []
  profileField.value = ''
  columnProfile.value = null
  resetValueMapping()
  profileError.value = ''
  profileBusy.value = false
  cleanedPreview.value = null
  cleanRules.value = []
  qualityError.value = ''
  queryResult.value = null
  queryError.value = ''
  qualityBusy.value = false
  if (!qualityId.value) {
    void loadQueryPresets()
    return false
  }
  qualityBusy.value = true
  try {
    const result = await requestJson(`/api/demo/join/datasets/${encodeURIComponent(qualityId.value)}/quality`)
    if (version === qualityVersion) {
      quality.value = result
      splitSourceColumn.value = result.columns[0] || ''
      splitNewColumns.value = splitColumnDefaults(splitColumnCount.value)
      try {
        const metadata = await requestJson(`/api/demo/pivot/datasets/${encodeURIComponent(qualityId.value)}/columns`)
        if (version === qualityVersion) qualityColumnMetadata.value = metadata.columns || []
      } catch {
        // 字段名称仍可用于数量汇总，元数据接口不可用时保留此能力。
      }
      await loadQueryPresets()
      return true
    }
    return false
  } catch (exception) {
    if (version === qualityVersion) qualityError.value = exception.message
    return false
  } finally {
    if (version === qualityVersion) qualityBusy.value = false
  }
}

function previewColumnHeaderId(column) {
  return `quality-column-${encodeURIComponent(column)}`
}

async function focusPreviewColumn(column) {
  void loadColumnProfile(column)
  await nextTick()
  const header = document.getElementById(previewColumnHeaderId(column))
  header?.focus({preventScroll: true})
  header?.scrollIntoView({block: 'center', inline: 'center'})
}

async function loadColumnProfile(column) {
  if (!qualityId.value) return false
  const version = ++columnProfileVersion
  const datasetId = qualityId.value
  profileField.value = column
  splitSourceColumn.value = column
  splitNewColumns.value = splitColumnDefaults(splitColumnCount.value)
  resetColumnOperationPreview()
  columnProfile.value = null
  resetValueMapping()
  profileError.value = ''
  profileBusy.value = true
  try {
    const profilePath = `/api/demo/join/datasets/${encodeURIComponent(datasetId)}/columns/${encodeURIComponent(column)}`
    const [profile, values] = await Promise.all([
      requestJson(`${profilePath}/profile`),
      requestJson(`${profilePath}/values`),
    ])
    if (version === columnProfileVersion && datasetId === qualityId.value) {
      columnProfile.value = profile
      valueMappingOptions.value = values.values || []
      return true
    }
    return false
  } catch (exception) {
    if (version === columnProfileVersion) profileError.value = exception.message
    return false
  } finally {
    if (version === columnProfileVersion) profileBusy.value = false
  }
}

function resetValueMappingPreview() {
  valueMappingVersion++
  valueMappingPreview.value = null
  valueMappingError.value = ''
  valueMappingMessage.value = ''
}

function resetValueMapping() {
  valueMappingVersion++
  valueMappingOptions.value = []
  valueMappingSources.value = []
  valueMappingTarget.value = ''
  valueMappingPreview.value = null
  valueMappingError.value = ''
  valueMappingMessage.value = ''
}

function splitColumnDefaults(count) {
  const usedNames = new Set((quality.value?.columns || []).map(column => column.toLocaleLowerCase()))
  const names = []
  for (let index = 0; index < count; index++) {
    const baseName = `${splitSourceColumn.value || '拆分字段'}_${index + 1}`
    let name = baseName
    let suffix = 2
    while (usedNames.has(name.toLocaleLowerCase())) {
      name = `${baseName}_${suffix}`
      suffix++
    }
    usedNames.add(name.toLocaleLowerCase())
    names.push(name)
  }
  return names
}

function resetColumnOperationPreview() {
  columnOperationVersion++
  columnOperationPreview.value = null
  columnOperationError.value = ''
  columnOperationMessage.value = ''
}

function moveMergeColumn(index, offset) {
  const targetIndex = index + offset
  if (columnOperationBusy.value || valueMappingBusy.value || targetIndex < 0 || targetIndex >= mergeColumns.value.length) return
  const columns = [...mergeColumns.value]
  const movedColumn = columns[index]
  columns[index] = columns[targetIndex]
  columns[targetIndex] = movedColumn
  mergeColumns.value = columns
  resetColumnOperationPreview()
}

function resetColumnOperation() {
  resetColumnOperationPreview()
  splitSourceColumn.value = ''
  splitColumnCount.value = 2
  splitNewColumns.value = ['', '']
  mergeColumns.value = []
  mergeNewColumn.value = ''
}

function updateSplitColumnDefaults() {
  splitNewColumns.value = splitColumnDefaults(splitColumnCount.value)
  resetColumnOperationPreview()
}

function resizeSplitColumns() {
  const count = splitColumnCount.value
  if (!Number.isInteger(count) || count < 1 || count > 50) {
    columnOperationError.value = '拆分列数必须在 1 至 50 之间。'
    columnOperationPreview.value = null
    return
  }
  const names = splitNewColumns.value.slice(0, count)
  while (names.length < count) names.push(splitColumnDefaults(count)[names.length])
  splitNewColumns.value = names
  resetColumnOperationPreview()
}

function columnOperationPayload() {
  if (columnOperation.value === 'split') {
    return {
      operation: 'split',
      column: splitSourceColumn.value,
      delimiter: splitDelimiter.value,
      max_columns: splitColumnCount.value,
      new_columns: splitNewColumns.value.map(name => name.trim()),
    }
  }
  return {
    operation: 'merge',
    columns: [...mergeColumns.value],
    separator: mergeSeparator.value,
    new_column: mergeNewColumn.value.trim(),
    skip_empty: mergeSkipEmpty.value,
  }
}

async function previewColumnOperation() {
  if (!canPreviewColumnOperation.value || columnOperationBusy.value) return
  const version = ++columnOperationVersion
  const datasetId = qualityId.value
  columnOperationBusy.value = 'preview'
  columnOperationError.value = ''
  columnOperationMessage.value = ''
  try {
    const result = await requestJson(`/api/demo/join/datasets/${encodeURIComponent(datasetId)}/column-split-merge/preview`, {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(columnOperationPayload()),
    })
    if (version === columnOperationVersion && datasetId === qualityId.value) {
      columnOperationPreview.value = result
    }
  } catch (exception) {
    if (version === columnOperationVersion) columnOperationError.value = exception.message
  } finally {
    if (version === columnOperationVersion) columnOperationBusy.value = ''
  }
}

async function applyColumnOperation() {
  if (!columnOperationPreview.value || !canPreviewColumnOperation.value || columnOperationBusy.value) return
  const datasetId = qualityId.value
  const payload = columnOperationPayload()
  const outputColumn = payload.operation === 'split' ? payload.new_columns[0] : payload.new_column
  columnOperationBusy.value = 'apply'
  columnOperationError.value = ''
  columnOperationMessage.value = ''
  try {
    await requestJson(`/api/demo/join/datasets/${encodeURIComponent(datasetId)}/column-split-merge/apply`, {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(payload),
    })
    columnOperationPreview.value = null
    const datasetsLoaded = await loadDatasets()
    const qualityLoaded = datasetsLoaded && await loadQuality()
    const profileLoaded = qualityLoaded && await loadColumnProfile(outputColumn)
    if (!profileLoaded) {
      qualityError.value = '字段操作已应用，但当前数据刷新失败，请重新选择数据表后核对结果。'
      return
    }
    columnOperationMessage.value = '字段操作已应用。当前数据表、图表、筛选和 CSV 下载将使用更新后的数据。'
  } catch (exception) {
    columnOperationError.value = exception.message
  } finally {
    columnOperationBusy.value = ''
  }
}

async function previewValueMapping() {
  if (!canPreviewValueMapping.value || valueMappingBusy.value) return
  const version = ++valueMappingVersion
  const datasetId = qualityId.value
  const column = profileField.value
  valueMappingBusy.value = 'preview'
  valueMappingError.value = ''
  valueMappingMessage.value = ''
  try {
    const result = await requestJson(`/api/demo/join/datasets/${encodeURIComponent(datasetId)}/value-mapping/preview`, {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({column, source_values: [...valueMappingSources.value], target_value: valueMappingTarget.value}),
    })
    if (version === valueMappingVersion && datasetId === qualityId.value && column === profileField.value) {
      valueMappingPreview.value = result
    }
  } catch (exception) {
    if (version === valueMappingVersion) valueMappingError.value = exception.message
  } finally {
    valueMappingBusy.value = ''
  }
}

async function applyValueMapping() {
  if (!valueMappingPreview.value?.affected_rows || !canPreviewValueMapping.value || valueMappingBusy.value) return
  const datasetId = qualityId.value
  const column = profileField.value
  valueMappingBusy.value = 'apply'
  valueMappingError.value = ''
  valueMappingMessage.value = ''
  try {
    await requestJson(`/api/demo/join/datasets/${encodeURIComponent(datasetId)}/value-mapping/apply`, {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({column, source_values: [...valueMappingSources.value], target_value: valueMappingTarget.value}),
    })
    valueMappingPreview.value = null
    valueMappingSources.value = []
    const datasetsLoaded = await loadDatasets()
    const qualityLoaded = datasetsLoaded && await loadQuality()
    const profileLoaded = qualityLoaded && await loadColumnProfile(column)
    if (!profileLoaded) {
      qualityError.value = '映射已应用，但当前数据刷新失败，请重新选择数据表后核对结果。'
      return
    }
    valueMappingMessage.value = '已统一字段取值。当前数据表、图表、筛选和下载将使用更新后的数据。'
  } catch (exception) {
    valueMappingError.value = exception.message
  } finally {
    valueMappingBusy.value = ''
  }
}

function focusQueryField(profile) {
  const commonValue = profile.common_values?.[0]?.value
  const hasCommonValue = commonValue != null
  selectedQueryPresetId.value = ''
  queryPresetName.value = `${profile.column} 字段筛选`
  queryConditions.value = [{
    field: profile.column,
    operator: hasCommonValue ? 'eq' : 'not_empty',
    value: hasCommonValue ? String(commonValue) : '',
  }]
  queryResult.value = null
  queryError.value = ''
  document.getElementById('query-presets')?.scrollIntoView({behavior: 'smooth', block: 'start'})
}

function focusChartField(profile) {
  chartFocusRequest.field = profile.column
  chartFocusRequest.kind = profile.kind
  chartFocusRequest.version++
  document.getElementById('data-chart')?.scrollIntoView({behavior: 'smooth', block: 'start'})
}

function formatPercent(value) {
  return `${(Number(value || 0) * 100).toFixed(1)}%`
}

function formatNumber(value) {
  return new Intl.NumberFormat('zh-CN', {maximumFractionDigits: 2}).format(Number(value))
}

function profileKindLabel(kind) {
  return ({numeric: '数值', date: '日期', boolean: '布尔值', text: '文本', empty: '空值'})[kind] || '未知类型'
}

async function loadQueryPresets(preferredPresetId = '') {
  const version = ++queryPresetsVersion
  queryBusy.value = ''
  queryPresets.value = []
  selectedQueryPresetId.value = ''
  queryPresetName.value = ''
  queryConditions.value = [{field: quality.value?.columns?.[0] || '', operator: 'eq', value: ''}]
  queryResult.value = null
  queryError.value = ''
  if (!qualityId.value) return
  queryBusy.value = 'list'
  try {
    const result = await requestJson(`/api/demo/join/datasets/${encodeURIComponent(qualityId.value)}/query-presets`)
    if (version !== queryPresetsVersion) return
    queryPresets.value = result.presets || []
    syncJoinQueryPresets(qualityId.value, queryPresets.value)
    const selected = queryPresets.value.find(preset => preset.id === preferredPresetId) || queryPresets.value[0]
    if (selected) {
      selectedQueryPresetId.value = selected.id
      setQueryPresetEditor(selected)
    }
  } catch (exception) {
    if (version === queryPresetsVersion) queryError.value = exception.message
  } finally {
    if (version === queryPresetsVersion) queryBusy.value = ''
  }
}

function setQueryPresetEditor(preset) {
  queryPresetName.value = preset.name
  queryConditions.value = preset.conditions.map(condition => ({...condition}))
  queryResult.value = null
}

function selectQueryPreset() {
  const preset = queryPresets.value.find(item => item.id === selectedQueryPresetId.value)
  queryError.value = ''
  queryResult.value = null
  if (preset) setQueryPresetEditor(preset)
}

function resetQueryResult() {
  queryResult.value = null
  queryError.value = ''
}

function addQueryCondition() {
  queryConditions.value.push({field: quality.value?.columns?.[0] || '', operator: 'eq', value: ''})
  resetQueryResult()
}

function removeQueryCondition(index) {
  queryConditions.value.splice(index, 1)
  resetQueryResult()
}

function queryPresetsPath() {
  return `/api/demo/join/datasets/${encodeURIComponent(qualityId.value)}/query-presets`
}

function presetFromResponse(result) {
  return result.preset || result
}

async function saveQueryPreset() {
  if (!qualityId.value || !queryConditionsValid.value || !queryPresetName.value || queryBusy.value) return
  queryBusy.value = 'save'
  queryError.value = ''
  try {
    const result = await requestJson(queryPresetsPath(), {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({name: queryPresetName.value, conditions: queryConditions.value}),
    })
    const preset = presetFromResponse(result)
    queryPresets.value.push(preset)
    syncJoinQueryPresets(qualityId.value, queryPresets.value)
    selectedQueryPresetId.value = preset.id
    setQueryPresetEditor(preset)
  } catch (exception) {
    queryError.value = exception.message
  } finally {
    queryBusy.value = ''
  }
}

async function renameQueryPreset() {
  if (!selectedQueryPresetId.value || !queryPresetName.value || queryBusy.value) return
  queryBusy.value = 'rename'
  queryError.value = ''
  try {
    const result = await requestJson(`${queryPresetsPath()}/${encodeURIComponent(selectedQueryPresetId.value)}/rename`, {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({name: queryPresetName.value}),
    })
    const renamed = presetFromResponse(result)
    const index = queryPresets.value.findIndex(preset => preset.id === renamed.id)
    if (index !== -1) queryPresets.value[index] = renamed
    syncJoinQueryPresets(qualityId.value, queryPresets.value)
    setQueryPresetEditor(renamed)
  } catch (exception) {
    queryError.value = exception.message
  } finally {
    queryBusy.value = ''
  }
}

async function deleteQueryPreset() {
  if (!selectedQueryPresetId.value || queryBusy.value) return
  queryBusy.value = 'delete'
  queryError.value = ''
  try {
    await requestJson(`${queryPresetsPath()}/${encodeURIComponent(selectedQueryPresetId.value)}`, {method: 'DELETE'})
    queryPresets.value = queryPresets.value.filter(preset => preset.id !== selectedQueryPresetId.value)
    syncJoinQueryPresets(qualityId.value, queryPresets.value)
    const next = queryPresets.value[0]
    selectedQueryPresetId.value = next?.id || ''
    queryResult.value = null
    if (next) setQueryPresetEditor(next)
    else {
      queryPresetName.value = ''
      queryConditions.value = [{field: quality.value?.columns?.[0] || '', operator: 'eq', value: ''}]
    }
  } catch (exception) {
    queryError.value = exception.message
  } finally {
    queryBusy.value = ''
  }
}

async function applyQueryPreset() {
  if (!selectedQueryPresetId.value || queryBusy.value) return
  const datasetId = qualityId.value
  const presetId = selectedQueryPresetId.value
  queryBusy.value = 'apply'
  queryError.value = ''
  queryResult.value = null
  try {
    const result = await requestJson(`${queryPresetsPath()}/${encodeURIComponent(presetId)}/apply`, {method: 'POST'})
    if (datasetId === qualityId.value) queryResult.value = result.result || result
    joinPresetSelections[datasetId] = presetId
  } catch (exception) {
    queryError.value = exception.message
  } finally {
    queryBusy.value = ''
  }
}

function resetCleanPreview() {
  cleanedPreview.value = null
}

async function previewCleaned() {
  if (!qualityId.value || cleanBusy.value) return
  const version = qualityVersion
  cleanBusy.value = 'preview'
  qualityError.value = ''
  try {
    const result = await requestJson(`/api/demo/join/datasets/${encodeURIComponent(qualityId.value)}/clean-preview`, {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({rules: [...cleanRules.value]}),
    })
    if (version === qualityVersion) cleanedPreview.value = result
  } catch (exception) {
    if (version === qualityVersion) qualityError.value = exception.message
  } finally {
    cleanBusy.value = ''
  }
}

async function downloadCleaned() {
  if (!qualityId.value || cleanBusy.value) return
  const datasetName = quality.value.dataset.name
  cleanBusy.value = 'download'
  qualityError.value = ''
  try {
    const response = await fetch(`/api/demo/join/datasets/${encodeURIComponent(qualityId.value)}/clean.csv`, {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({rules: [...cleanRules.value]}),
    })
    if (!response.ok) {
      const result = await response.json().catch(() => null)
      throw new Error(result?.detail || `下载失败（HTTP ${response.status}）`)
    }
    const blob = await response.blob()
    const url = URL.createObjectURL(blob)
    const anchor = document.createElement('a')
    anchor.href = url
    anchor.download = `${datasetName}_清理后.csv`
    document.body.appendChild(anchor)
    anchor.click()
    anchor.remove()
    window.setTimeout(() => URL.revokeObjectURL(url), 1000)
  } catch (exception) {
    qualityError.value = exception.message || '下载清理后 CSV 失败。'
  } finally {
    cleanBusy.value = ''
  }
}

function formatIssueLabel(type) {
  return ({
    surrounding_whitespace: '首尾空格',
    mixed_date_formats: '日期格式不一致',
    mixed_value_formats: '值格式不一致',
  })[type] || type
}

function formatCounts(formats) {
  return `，格式分布：${Object.entries(formats).map(([name, count]) => `${name} ${count} 条`).join('、')}`
}

function resetPreview() {
  resultVersion++
  preview.value = null
  execution.value = null
  savedDataset.value = null
  error.value = ''
  exportMessage.value = ''
  resetFanoutResult()
}

function addKeyPair() {
  keyPairs.value.push({left: '', right: ''})
  resetPreview()
}

function removeKeyPair(index) {
  keyPairs.value.splice(index, 1)
  resetPreview()
}

function requestPayload(includeResultOptions = true) {
  const payload = {
    left_dataset_id: leftId.value,
    right_dataset_id: rightId.value,
    key_pairs: keyPairs.value.map(pair => ({...pair})),
    join_type: joinType.value,
    suffixes: {...suffixes},
    output_columns: outputColumns(),
  }
  if (includeResultOptions) {
    if (resultMode.value === 'summary') {
      payload.summary = {group_column: summaryGroupColumn.value, value_column: summaryValueColumn.value}
    }
    const queryPresets = {}
    if (joinPresetSelections[leftId.value]) queryPresets.left = joinPresetSelections[leftId.value]
    if (joinPresetSelections[rightId.value]) queryPresets.right = joinPresetSelections[rightId.value]
    if (Object.keys(queryPresets).length) payload.query_presets = queryPresets
  }
  return payload
}

async function previewJoin() {
  if (!canPreview.value || !selectedOutputFields.value.length || summaryValidationMessage.value || busy.value) return
  const version = ++resultVersion
  busy.value = 'preview'
  error.value = ''
  exportMessage.value = ''
  savedDataset.value = null
  try {
    const result = await requestJson('/api/demo/join/preview', {
      method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(requestPayload()),
    })
    if (version === resultVersion) preview.value = result
  } catch (exception) {
    if (version === resultVersion) error.value = exception.message
  } finally {
    busy.value = ''
  }
}

async function executeSql() {
  if (!preview.value || busy.value) return
  const version = ++resultVersion
  const body = JSON.stringify(requestPayload())
  busy.value = 'execute'
  error.value = ''
  execution.value = null
  try {
    const result = await requestJson('/api/demo/join/execute', {
      method: 'POST', headers: {'Content-Type': 'application/json'}, body,
    })
    if (version === resultVersion) execution.value = result
  } catch (exception) {
    if (version === resultVersion) error.value = exception.message
  } finally {
    busy.value = ''
  }
}

async function saveJoin() {
  if (!preview.value || !saveName.value || busy.value) return
  const version = ++resultVersion
  busy.value = 'save'
  error.value = ''
  try {
    const result = await requestJson('/api/demo/join/save', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({...requestPayload(), name: saveName.value}),
    })
    if (version === resultVersion) savedDataset.value = result.dataset
    await loadDatasets()
  } catch (exception) {
    if (version === resultVersion) error.value = exception.message
  } finally {
    busy.value = ''
  }
}

async function downloadFile(path, filename, mode) {
  if (!preview.value || busy.value) return
  busy.value = mode
  error.value = ''
  exportMessage.value = ''
  try {
    const response = await fetch(path, {
      method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(requestPayload()),
    })
    if (!response.ok) {
      const result = await response.json().catch(() => null)
      throw new Error(result?.detail || `导出失败（HTTP ${response.status}）`)
    }
    const blob = await response.blob()
    const url = URL.createObjectURL(blob)
    const anchor = document.createElement('a')
    anchor.href = url
    anchor.download = filename
    document.body.appendChild(anchor)
    anchor.click()
    anchor.remove()
    URL.revokeObjectURL(url)
    exportMessage.value = {
      csv: '合并 CSV 已开始下载。',
      sql: 'SQL 已开始下载，可在 SQLite 中执行。',
      'model-json': '标准建模输入 JSON 已开始下载。',
      dictionary: '字段字典 Markdown 已开始下载。',
    }[mode] || '导出文件已开始下载。'
  } catch (exception) {
    error.value = exception.message || '导出失败。'
  } finally {
    busy.value = ''
  }
}

function downloadCsv() {
  return downloadFile('/api/demo/join/export/csv', 'join-result.csv', 'csv')
}

function downloadSql() {
  return downloadFile('/api/demo/join/export/sql', 'join-result.sql', 'sql')
}

function downloadModelInput() {
  return downloadFile('/api/demo/join/export/model-input.json', 'join-model-input.json', 'model-json')
}

function downloadFieldDictionary() {
  return downloadFile('/api/demo/join/export/dictionary.md', 'join-field-dictionary.md', 'dictionary')
}

function openModeling() {
  if (savedDataset.value) router.push({path: '/studio', query: {dataset_id: savedDataset.value.id}})
}

function formatRows(rows) {
  return rows.map(source => {
    const rowNumber = source.row_number ?? [source.left_row_number, source.right_row_number].filter(value => value != null).join('/')
    const label = rowNumber ? `CSV 第 ${rowNumber} 行` : '关联结果行'
    return `${label}: ${JSON.stringify(source.values ?? source.row ?? source)}`
  }).join('\n')
}

function keyLabel(value) {
  if (value == null) return '—'
  if (typeof value !== 'object') return String(value)
  const parts = [
    value.left != null ? `左表 ${formatKeyPart(value.left)}` : '',
    value.right != null ? `右表 ${formatKeyPart(value.right)}` : '',
    value.value != null ? `关联值 ${formatKeyPart(value.value)}` : '',
  ].filter(Boolean)
  return parts.join(' · ') || JSON.stringify(value)
}

function formatKeyPart(value) {
  return Array.isArray(value) ? value.map(item => item ?? '空值').join(' / ') : String(value)
}
</script>

<style scoped>
.join-page{max-width:1240px;margin:40px auto;padding:0 24px 72px;color:var(--color-text,#18252d)}
.eyebrow{font-size:12px;letter-spacing:.18em;color:var(--color-accent,#087f8c)}
h1{font-size:clamp(30px,4vw,46px);letter-spacing:-.03em;margin:14px 0}
h2{font-size:21px;margin:0 0 12px}h3{font-size:16px;margin:10px 0}
.intro,.hint,.section-heading p,.preview-panel p{line-height:1.65;color:var(--color-text-secondary,#546374)}
.panel{border:1px solid #a6b4b8;border-radius:14px;padding:22px;margin:22px 0}
.section-heading{display:flex;justify-content:space-between;align-items:center;gap:18px}.section-heading p{margin:5px 0 12px}
.fanout-panel{margin:22px 0;padding:18px;border:1px solid #a6b4b8;border-radius:12px;background:var(--color-bg-elevated,#f7fafb)}
.fanout-controls{display:grid;grid-template-columns:minmax(180px,1fr) minmax(220px,1.4fr) auto;gap:12px;align-items:end}
.fanout-controls label{display:grid;gap:7px;font-size:13px;font-weight:600}
.fanout-summary{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px;margin:16px 0}
.fanout-summary article{display:grid;gap:5px;min-width:0;padding:12px;border:1px solid #ccd4d6;border-radius:9px;background:var(--color-bg,#fff)}
.fanout-summary span,.fanout-summary small{color:#65767b;font-size:12px;line-height:1.5}
.fanout-summary strong{font-size:19px;overflow-wrap:anywhere;font-variant-numeric:tabular-nums}
.fanout-results{margin-top:18px}
.fanout-results h4{margin:0;font-size:14px}
.fanout-key{white-space:normal;overflow-wrap:anywhere}
.verification-sql pre{max-height:360px;overflow:auto;white-space:pre-wrap;overflow-wrap:anywhere;background:var(--color-bg,#fff);padding:12px;border:1px solid #ccd4d6;border-radius:8px;font-size:12px;line-height:1.55}
.file-picker,.selection-grid label,.key-row label,.save-controls label{display:grid;gap:7px;font-size:13px;font-weight:600}
.file-picker{display:inline-grid;margin-top:14px}
.selection-grid{display:grid;grid-template-columns:repeat(3,minmax(160px,1fr));gap:14px;margin:18px 0}
.join-preset-controls{grid-template-columns:repeat(2,minmax(160px,1fr))}
.join-result-controls{margin:18px 0;padding-top:4px;border-top:1px solid #ccd4d6}
select,input{min-width:0;padding:10px;border:1px solid #a6b4b8;border-radius:8px;background:var(--color-bg-elevated,#f7fafb);color:inherit}
button,.button{padding:10px 15px;border:1px solid transparent;border-radius:8px;background:var(--color-accent,#087f8c);color:#fff;cursor:pointer;text-decoration:none;font:inherit;font-size:13px}
button:disabled{opacity:.5;cursor:default}.secondary{background:transparent;border-color:#789096;color:var(--color-text,#283848)}
.text-button{background:transparent;color:var(--color-accent,#087f8c);padding:4px}.key-section{margin:22px 0}.key-row{display:grid;grid-template-columns:minmax(160px,1fr) auto minmax(160px,1fr) auto;gap:12px;align-items:end;margin:12px 0}.equals{padding-bottom:10px;color:#65767b}
.remove-button{background:transparent;color:#a43b35;border-color:#c78e89}.suffix-controls{margin:18px 0}.suffix-controls summary{cursor:pointer;color:var(--color-accent,#087f8c);margin-bottom:8px}
.primary{background:var(--color-accent,#087f8c);color:#fff}.error{color:#b42318;margin:16px 0}.hint{font-size:13px}
.summary-grid{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;margin:20px 0}.summary-grid article{border:1px solid #a6b4b8;border-radius:12px;padding:16px}.summary-grid span,.summary-grid small{display:block;color:#65767b;font-size:13px}.summary-grid strong{display:block;font-size:26px;margin:6px 0;font-variant-numeric:tabular-nums}
.expansion-example{border-top:1px solid #ccd4d6;padding:12px 0}.example-columns{display:grid;grid-template-columns:1fr 1fr;gap:14px}.example-columns h4{font-size:13px;margin:4px 0}.example-columns pre{white-space:pre-wrap;overflow-wrap:anywhere;background:var(--color-bg-elevated,#f7fafb);padding:12px;border-radius:8px;margin:0;font-size:12px}
.unmatched-panel .example-columns h3{font-size:14px}.unmatched-panel .example-columns pre,.joined-example-rows{white-space:pre-wrap;overflow-wrap:anywhere;background:var(--color-bg-elevated,#f7fafb);padding:12px;border-radius:8px;margin:0;font-size:12px}
.table-scroll{overflow:auto;margin-top:12px}table{border-collapse:collapse;width:100%;font-size:13px}td,th{border-bottom:1px solid #ccd4d6;padding:9px 11px;text-align:left;white-space:nowrap}td{max-width:280px;overflow:hidden;text-overflow:ellipsis}
.executed-sql{white-space:pre-wrap;overflow-wrap:anywhere;background:var(--color-bg-elevated,#f7fafb);padding:12px;border-radius:8px}
.save-controls,.actions{display:flex;align-items:end;gap:12px;flex-wrap:wrap}.save-controls label{min-width:min(360px,100%);flex:1}.saved-result{margin-top:20px;padding-top:14px;border-top:1px solid #ccd4d6}.saved-result p{color:#546374}.actions{align-items:center}
.quality-picker{display:grid;gap:7px;min-width:min(300px,100%);font-size:13px;font-weight:600}.quality-summary{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;margin:18px 0}.quality-summary article{border:1px solid #a6b4b8;border-radius:10px;padding:14px}.quality-summary span{display:block;color:#65767b;font-size:13px}.quality-summary strong{display:block;font-size:24px;margin-top:5px;font-variant-numeric:tabular-nums}.quality-details{display:grid;grid-template-columns:1fr 1fr;gap:20px;padding:12px 0;border-top:1px solid #ccd4d6}.quality-details h3,.clean-controls h3,.quality-table h3{margin:8px 0}.quality-details ul{padding-left:20px;margin:8px 0}.quality-details li{margin:6px 0;line-height:1.5}.quality-note,.clean-stats{line-height:1.6;color:#546374}.rule-options{display:flex;flex-wrap:wrap;gap:10px 20px;margin:14px 0 18px}.rule-options label{display:flex;align-items:center;gap:7px;font-size:14px}.quality-table{max-height:460px;border-top:1px solid #ccd4d6;padding-top:12px}.quality-table table{min-width:max-content}.quality-table thead{position:sticky;top:0;background:var(--color-bg-elevated,#f7fafb)}.cleaned-table{margin-top:22px}.cleaned-table .section-heading{align-items:flex-start}
.quality-table thead .column-header{display:grid;gap:3px;width:100%;padding:4px 2px;border:0;border-radius:6px;background:transparent;color:inherit;text-align:left;white-space:normal;font-weight:600}.quality-table thead .column-header span{color:var(--color-accent,#087f8c);font-size:11px;font-weight:400}.quality-table thead .column-header:hover{background:rgba(8,127,140,.08)}.quality-table thead .column-header:focus-visible{outline:2px solid var(--color-accent,#087f8c);outline-offset:2px}.quality-table thead .column-header[aria-pressed="true"]{background:rgba(8,127,140,.12)}
.column-profile-overview{margin:18px 0;padding-top:10px;border-top:1px solid #ccd4d6}
.column-profile-overview .actions{flex-shrink:0}
.profile-overview-controls{display:flex;flex-wrap:wrap;align-items:end;gap:12px}
.profile-overview-controls label{display:grid;gap:7px;min-width:0;font-size:13px;font-weight:600}
.profile-overview-controls label:first-child{flex:1 1 200px;max-width:420px}
.profile-overview-controls .profile-null-filter{display:flex;align-items:center;min-height:38px;cursor:pointer}
.profile-overview-table{max-height:340px;font-variant-numeric:tabular-nums}
.profile-overview-table thead{position:sticky;top:0;background:var(--color-bg-elevated,#f7fafb)}
.profile-top-values{min-width:180px;white-space:normal;overflow-wrap:anywhere;line-height:1.6}
.profile-field-link{padding:2px 0;background:transparent;color:var(--color-accent,#087f8c);font-weight:600;text-align:left}
.profile-field-link:hover,.profile-field-link:focus-visible{text-decoration:underline}
.column-profile{
  margin:14px 0 20px;
  padding:16px;
  border:1px solid #ccd4d6;
  border-radius:10px;
  background:var(--color-bg-elevated,#f7fafb);
}
.column-profile .section-heading{margin-bottom:14px}
.column-profile .section-heading h3{margin:0}
.profile-summary{
  display:grid;
  grid-template-columns:repeat(auto-fit,minmax(130px,1fr));
  gap:9px;
}
.profile-summary article{
  display:grid;
  align-content:start;
  gap:4px;
  min-width:0;
  padding:10px 12px;
  border:1px solid #d9e0e2;
  border-radius:8px;
  background:var(--color-bg,#fff);
}
.profile-summary span,.profile-summary small{color:#65767b;font-size:12px;line-height:1.5}
.profile-summary strong{font-size:17px;line-height:1.4;overflow-wrap:anywhere;font-variant-numeric:tabular-nums}
.profile-columns{
  display:grid;
  grid-template-columns:repeat(2,minmax(0,1fr));
  gap:16px;
  margin-top:15px;
}
.profile-columns h4{margin:0 0 7px;font-size:13px}
.common-values,.distribution-buckets{display:grid;gap:5px;margin:0;padding:0;list-style:none}
.common-values li,.distribution-buckets li{
  display:flex;
  justify-content:space-between;
  gap:12px;
  padding:6px 0;
  border-bottom:1px solid #e2e7e8;
}
.common-value-choice{display:flex;align-items:center;gap:8px;min-width:0;font-weight:400}
.common-value-choice input{flex:0 0 auto}
.common-values li span{min-width:0;overflow-wrap:anywhere}
.common-values small,.distribution-buckets small{flex-shrink:0;color:#65767b;font-size:12px}
.value-mapping-controls{margin-top:18px;padding-top:14px;border-top:1px solid #d9e0e2}
.value-mapping-controls h4{margin:0 0 6px;font-size:14px}
.value-mapping-controls>label{display:grid;gap:7px;max-width:480px;margin-top:12px;font-size:13px;font-weight:600}
.mapping-preview{max-height:330px;margin-top:14px;padding-top:12px;border-top:1px solid #d9e0e2}
.mapping-preview .section-heading{align-items:center;margin-bottom:8px}
.mapping-preview .section-heading h4{margin:0}
.profile-actions{margin-top:14px}
.profile-actions button{min-height:40px}
.query-presets{border:1px solid #ccd4d6;border-radius:10px;padding:16px;margin:18px 0}.preset-controls{display:grid;grid-template-columns:minmax(180px,1fr) minmax(220px,2fr);gap:12px;margin:14px 0}.preset-controls label,.query-condition label{display:grid;gap:7px;font-size:13px;font-weight:600}.query-condition{display:grid;grid-template-columns:minmax(140px,1fr) minmax(140px,1fr) minmax(160px,1.5fr) auto;gap:10px;align-items:end;margin:12px 0}.query-value-placeholder{padding:10px;color:#65767b;font-size:13px}.filtered-table{max-height:460px}.filtered-table .section-heading{align-items:flex-start}.filtered-table .section-heading p{margin-bottom:0}
@media(max-width:760px){.join-page{padding:0 15px 48px}.panel{padding:15px}.section-heading{align-items:flex-start;flex-direction:column}.selection-grid,.summary-grid,.example-columns{grid-template-columns:1fr 1fr}.key-row{grid-template-columns:1fr 1fr}.equals{display:none}}
@media(max-width:760px){.quality-summary{grid-template-columns:1fr 1fr}.quality-details{grid-template-columns:1fr}}
@media(max-width:760px){.fanout-controls{grid-template-columns:1fr}.fanout-controls button{justify-self:start}}
@media(max-width:520px){.selection-grid,.summary-grid,.example-columns,.key-row,.quality-summary,.preset-controls,.query-condition,.profile-columns{grid-template-columns:1fr}.file-picker input{max-width:100%}.column-profile{padding:12px}.profile-summary{grid-template-columns:repeat(2,minmax(0,1fr))}}
</style>
