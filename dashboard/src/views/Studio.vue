<template>
  <main class="studio">
    <header>
      <p class="eyebrow">WAREHOUSE STUDIO / V2</p>
      <h1>数仓建模工作台</h1>
      <p>导入任意多张表，检查推断关系和分层蓝图，再编译四种 SQL 方言并在 SQLite 落表。</p>
    </header>

    <section class="panel" aria-labelledby="import-title">
      <h2 id="import-title">1. 导入并探查</h2>
      <form @submit.prevent="profileInput">
        <div class="controls">
          <label>来源类型<select v-model="mode" @change="resetImport"><option value="csv">多表 CSV</option><option value="sqlite">SQLite 数据库</option></select></label>
          <label>源文件
            <input :key="mode" type="file" :accept="mode === 'csv' ? '.csv' : '.db,.sqlite,.sqlite3'" :multiple="mode === 'csv'" @change="selectFiles($event.target.files)">
          </label>
          <button :disabled="!files.length || !!loading || joinBusy" type="submit">{{ loading === 'profile' ? '正在探查…' : '探查源数据' }}</button>
        </div>
      </form>
      <p class="note">{{ mode === 'csv' ? '选择 UTF-8 CSV，文件名用作表名。' : '选择一个 SQLite 数据库文件。' }} 数据文件最多 10 MiB。</p>
      <p v-if="error" role="alert" class="error">{{ error }}</p>
    </section>

    <section class="model-preview" aria-labelledby="model-preview-title">
      <h2 id="model-preview-title">单模型 SQL 预览</h2>
      <p class="note">只编译所选模型的 SQL，不读取源数据、不执行 SQL、不落表，也不会保存模型版本。</p>
      <div class="controls">
        <label>蓝图来源<select v-model="previewSource" :disabled="modelVersionsLoading && !modelVersions.length">
          <option value="current">当前审核中的蓝图</option>
          <option v-for="version in modelVersions" :key="'preview-' + version.id" :value="'saved:' + version.id">{{ versionLabel(version) }}</option>
        </select></label>
        <label>模型<select v-model="previewModel" :disabled="!previewModels.length">
          <option v-if="!previewModels.length" value="">暂无可选模型</option>
          <option v-for="name in previewModels" :key="name" :value="name">{{ name }}</option>
        </select></label>
        <label>SQL 方言<select v-model="previewDialect">
          <option v-for="(label, key) in DIALECTS" :key="key" :value="key">{{ label }}</option>
        </select></label>
        <button type="button" :disabled="previewLoading || !previewModels.includes(previewModel)" @click="previewInput">
          {{ previewLoading ? '正在生成预览…' : '预览 SQL（不执行）' }}
        </button>
        <button type="button" class="subtle" :disabled="!previewSql" @click="copyPreviewSql">复制 SQL</button>
        <button type="button" class="subtle" :disabled="!previewSql" @click="downloadPreviewSql">下载 SQL</button>
        <button type="button" class="subtle" :disabled="modelVersionsLoading" @click="loadModelVersions">刷新版本列表</button>
      </div>
      <p v-if="modelVersionsLoading" role="status" class="note">正在加载已保存版本…</p>
      <p v-if="previewSavedBlueprintLoading" role="status" class="note">正在读取所选版本的蓝图…</p>
      <p v-if="previewSourceError" role="alert" class="error">{{ previewSourceError }}</p>
      <p v-if="modelVersionsError" role="alert" class="error">{{ modelVersionsError }}</p>
      <p v-if="previewSource === 'current' && !blueprintText.trim() && modelVersionsLoading" role="status" class="note">
        当前没有审核中的蓝图，正在检查已保存版本…
      </p>
      <p v-else-if="previewSource === 'current' && !blueprintText.trim() && !modelVersionsLoading && modelVersions.length" role="status" class="note">
        当前没有可预览的蓝图。请先导入并探查数据，或选择一个已保存版本。
      </p>
      <p v-else-if="previewSource === 'current' && !blueprintText.trim() && !modelVersionsLoading && !modelVersions.length && modelVersionsError" role="status" class="note">
        当前没有审核中的蓝图，且暂时无法读取已保存版本。
      </p>
      <p v-else-if="previewSource === 'current' && !blueprintText.trim() && !modelVersionsLoading && !modelVersions.length && !modelVersionsError" role="status" class="note">
        当前没有可预览的蓝图。请先导入并探查数据。
      </p>
      <p v-if="previewSource === 'current' && previewBlueprintError" role="alert" class="error">{{ previewBlueprintError }}</p>
      <p v-if="previewBlueprint && !previewModels.length" role="status" class="note">所选蓝图中没有可选模型。</p>
      <p v-if="previewError" role="alert" class="error">{{ previewError }}</p>
      <p v-if="previewMessage" role="status" class="note">{{ previewMessage }}</p>
      <p v-if="previewLoading" role="status" class="note">正在生成所选模型的 SQL 预览…</p>
      <p v-else-if="previewSqlState === 'missing'" role="status" class="note">服务器没有为所选模型返回 SQL。</p>
      <p v-else-if="previewSqlState === 'blank'" role="status" class="note">服务器为所选模型返回了空白 SQL。</p>
      <p v-else-if="previewModels.length && !previewSql && !previewError" role="status" class="note">
        尚未生成 SQL 预览。选择模型和方言后点击“预览 SQL（不执行）”。
      </p>
      <div v-if="previewSql" class="sql-grid">
        <article>
          <h3>{{ previewModel }} · {{ DIALECTS[previewDialect] }}</h3>
          <pre tabindex="0"><code>{{ previewSql }}</code></pre>
        </article>
      </div>
    </section>

    <section class="model-query-preview" aria-labelledby="model-query-preview-title">
      <h2 id="model-query-preview-title">已保存模型查询结果预览</h2>
      <p class="note">选择一个已保存版本并执行只读查询。仅支持单条 SELECT 查询，结果最多返回 100 行。</p>
      <div class="controls">
        <label>模型版本
          <select v-model="queryVersionId" :disabled="modelVersionsLoading || !modelVersions.length || queryVersionLoading">
            <option value="">请选择已保存版本</option>
            <option v-for="version in modelVersions" :key="'query-' + version.id" :value="String(version.id)">{{ versionLabel(version) }}</option>
          </select>
        </label>
        <label>模型
          <select v-model="queryModel" :disabled="!queryModels.length || queryVersionLoading" @change="updateQueryModelSql">
            <option v-if="!queryModels.length" value="">暂无可选模型</option>
            <option v-for="name in queryModels" :key="'query-model-' + name" :value="name">{{ name }}</option>
          </select>
        </label>
        <label>最多返回行数
          <select v-model.number="queryLimit">
            <option :value="20">20 行</option>
            <option :value="50">50 行</option>
            <option :value="100">100 行</option>
          </select>
        </label>
        <button type="button" :disabled="queryLoading || queryVersionLoading || !queryVersionId || !queryModel || !querySql.trim()" @click="runQueryPreview">
          {{ queryLoading ? '正在查询…' : '预览查询结果' }}
        </button>
        <button type="button" class="subtle" :disabled="!queryModel || queryVersionLoading" @click="resetQuerySql">重置为模型查询</button>
        <button type="button" class="subtle" :disabled="queryVersionLoading || !queryVersionId || !queryModels.includes(queryModel)" @click="openSavedModelDependency">
          查看所选模型依赖
        </button>
      </div>
      <p v-if="modelVersionsLoading" role="status" class="note">正在加载已保存版本…</p>
      <p v-else-if="!modelVersions.length && !modelVersionsError" role="status" class="note">暂无已保存模型版本。编译并保存模型后即可查询。</p>
      <p v-if="modelVersionsError" role="alert" class="error">{{ modelVersionsError }}</p>
      <p v-if="queryVersionLoading" role="status" class="note">正在读取所选版本的模型…</p>
      <p v-if="queryVersionError" role="alert" class="error">{{ queryVersionError }}</p>
      <label class="query-sql-label">SQL 查询
        <textarea v-model="querySql" spellcheck="false" rows="5" :disabled="queryVersionLoading || !queryVersionId" placeholder="选择已保存版本和模型后会填入示例查询"></textarea>
      </label>
      <p v-if="queryError" role="alert" class="error">{{ queryError }}</p>
      <p v-if="queryLoading" role="status" class="note">正在查询已保存版本…</p>
      <template v-if="queryResult">
        <p role="status" class="query-result-summary">
          <template v-if="queryResult.rows.length">查询完成，共 {{ queryResult.total_count }} 行，当前显示 {{ queryResult.returned_count }} 行。</template>
          <template v-else>查询完成，没有匹配的行。</template>
          <span v-if="queryResult.truncated">结果已截断，仅显示前 {{ queryResult.returned_count }} 行。</span>
        </p>
        <div v-if="queryResult.columns.length" class="table-wrap query-result-table">
          <table>
            <thead><tr><th v-for="(column, columnIndex) in queryResult.columns" :key="`${column}-${columnIndex}`">{{ column }}</th></tr></thead>
            <tbody>
              <tr v-for="(row, rowIndex) in queryResult.rows" :key="rowIndex">
                <td v-for="(column, columnIndex) in queryResult.columns" :key="`${column}-${columnIndex}`">{{ queryCellValue(row[columnIndex]) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </template>
      <p v-else-if="!queryVersionId && !modelVersionsLoading && modelVersions.length" role="status" class="note">请选择已保存版本以开始查询。</p>
      <p v-else-if="queryVersionId && !queryVersionLoading && !queryVersionError && !queryModels.length" role="status" class="note">所选版本中没有可查询的模型。</p>
    </section>

    <section ref="savedModelDependenciesPanel" class="model-dependencies saved-model-dependencies" aria-labelledby="saved-model-dependencies-title" data-testid="saved-model-dependencies-panel">
      <h2 id="saved-model-dependencies-title">已保存模型依赖详情</h2>
      <p class="note">选择已保存版本，再从模型列表打开该版本中的模型详情；点击上下游模型可继续追踪。</p>
      <div class="controls">
        <label>模型版本
          <select v-model="savedDependencyVersionId" :disabled="modelVersionsLoading || !modelVersions.length || savedDependencyBlueprintLoading">
            <option value="">请选择已保存版本</option>
            <option v-for="version in modelVersions" :key="'saved-dependency-' + version.id" :value="String(version.id)">{{ versionLabel(version) }}</option>
          </select>
        </label>
        <button type="button" class="subtle" :disabled="modelVersionsLoading" @click="loadModelVersions">刷新版本列表</button>
      </div>
      <p v-if="modelVersionsLoading" role="status" class="note">正在加载已保存版本…</p>
      <p v-else-if="!modelVersions.length && !modelVersionsError" role="status" class="note">暂无已保存模型版本。编译并保存模型后即可查看依赖。</p>
      <p v-if="modelVersionsError" role="alert" class="error">{{ modelVersionsError }}</p>
      <p v-if="savedDependencyBlueprintLoading" role="status" class="note">正在读取所选版本的模型列表…</p>
      <p v-if="savedDependencyBlueprintError" role="alert" class="error">{{ savedDependencyBlueprintError }}</p>
      <p v-else-if="savedDependencyVersionId && !savedDependencyBlueprintLoading && savedDependencyBlueprint && !savedDependencyModels.length" role="status" class="note">所选版本中没有可用模型。</p>
      <div v-if="savedDependencyModels.length" class="saved-dependency-model-list" aria-label="已保存模型列表">
        <h3>模型列表</h3>
        <ul>
          <li v-for="name in savedDependencyModels" :key="'saved-dependency-model-' + name">
            <button type="button" class="subtle dependency-link" data-testid="saved-model-dependency-model" :aria-pressed="savedDependencyModel === name" @click="selectSavedModelDependency(name)">{{ name }}</button>
          </li>
        </ul>
      </div>
      <p v-if="savedDependencyLineageError" class="error" role="alert" data-testid="saved-model-field-lineage-error">{{ savedDependencyLineageError }}</p>
      <section v-if="savedModelDictionaryTable" class="saved-model-dictionary" aria-labelledby="saved-model-dictionary-title" data-testid="saved-model-field-dictionary">
        <div class="saved-model-dictionary-heading">
          <div>
            <h3 id="saved-model-dictionary-title">字段说明书</h3>
            <p class="note">{{ savedModelDictionaryTable.name }} · 版本 {{ savedDependencyVersionId }} · {{ savedModelDictionaryFields.length }} 个字段</p>
          </div>
          <button type="button" class="subtle" data-testid="saved-model-field-dictionary-download" :disabled="!savedModelDictionaryFields.length" @click="downloadSavedModelDictionary">下载 Markdown</button>
        </div>
        <div v-if="savedModelDictionaryFields.length" class="table-wrap">
          <table data-testid="saved-model-field-dictionary-table">
            <thead><tr><th scope="col">字段名</th><th scope="col">类型</th><th scope="col">字段说明</th><th scope="col">字段血缘</th></tr></thead>
            <tbody>
              <tr v-for="field in savedModelDictionaryFields" :key="field.name" data-testid="saved-model-dictionary-field">
                <th scope="row"><code>{{ field.name }}</code></th>
                <td>{{ field.type }}</td>
                <td><span v-if="field.description">{{ field.description }}</span><span v-else class="note" data-testid="saved-model-field-description-missing">暂无字段说明（请补充）</span></td>
                <td><button type="button" class="subtle" data-testid="saved-model-field-lineage" :disabled="savedDependencyBlueprintLoading || !savedDependencyDetail" :aria-label="`${savedDependencyModel}.${field.name} 查看字段血缘`" @click="openSavedModelFieldLineage(field.name)">查看血缘</button></td>
              </tr>
            </tbody>
          </table>
        </div>
        <p v-else class="note" role="status" data-testid="saved-model-field-dictionary-empty">此模型没有可展示的字段。</p>
      </section>
      <section v-if="savedDependencyVersionId && savedDependencyModel" class="saved-model-test-results" aria-labelledby="saved-model-test-results-title" data-testid="saved-model-test-results">
        <h3 id="saved-model-test-results-title">模型测试结果</h3>
        <p v-if="savedDependencyTestResultsLoading" role="status" class="note">正在读取所选模型的测试结果…</p>
        <p v-if="savedDependencyTestResultsError" class="error" role="alert">
          {{ savedDependencyTestResultsError }}
          <button type="button" class="subtle" :disabled="savedDependencyTestResultsLoading" @click="loadSavedModelTestResults">重试</button>
        </p>
        <ul v-if="savedDependencyTestResult?.test_results?.length" class="saved-model-test-result-list">
          <li v-for="(item, index) in savedDependencyTestResult.test_results" :key="`${item.name || 'test'}-${index}`">
            <p>名称：{{ item.name || '未命名测试' }}</p>
            <p>状态：{{ item.status === 'passed' ? '通过' : item.status === 'failed' ? '失败' : '未知' }}</p>
            <p>失败说明：{{ item.failure_reason || '—' }}</p>
            <p>执行时间：{{ item.executed_at || '—' }}</p>
          </li>
        </ul>
        <p v-else-if="savedDependencyTestResult && !savedDependencyTestResult.test_results.length" role="status" class="note" data-testid="saved-model-test-results-empty">
          此模型暂无测试结果。
        </p>
      </section>
      <p v-if="savedDependencyLoading" role="status" class="note">正在读取所选模型的依赖详情…</p>
      <p v-if="savedDependencyError" class="error" role="alert">
        {{ savedDependencyError }}
        <button type="button" class="subtle" :disabled="savedDependencyLoading || !savedDependencyModel" @click="loadSavedModelDependencies">重试</button>
      </p>
      <ModelDependencyMap :result="savedDependencyResult" @select="selectSavedModelDependency" />
      <template v-if="savedDependencyResult">
        <ModelDependencyMermaid :result="savedDependencyResult" />
        <p class="note">版本 {{ savedDependencyVersionId }} · {{ savedDependencyResult.table.name }} · {{ savedDependencyResult.table.layer || '未分层' }} · 来源：{{ savedDependencyResult.table.source || '—' }}</p>
        <section class="saved-model-sql-preview" aria-labelledby="saved-model-sql-preview-title" data-testid="saved-model-sql-preview">
          <h3 id="saved-model-sql-preview-title">{{ savedDependencyResult.table.name }} · SQL 预览</h3>
          <p class="note">只编译此已保存模型，不执行 SQL、不落表，也不会修改模型。</p>
          <div class="controls">
            <label>SQL 方言<select v-model="savedDependencySqlDialect">
              <option v-for="(label, key) in DIALECTS" :key="key" :value="key">{{ label }}</option>
            </select></label>
            <button type="button" :disabled="savedDependencySqlLoading || !savedDependencyResult.table?.name" @click="previewSavedModelSql">
              {{ savedDependencySqlLoading ? '正在生成预览…' : '预览 SQL（不执行）' }}
            </button>
            <button type="button" class="subtle" :disabled="!savedDependencySql" @click="copySavedModelSql">复制 SQL</button>
            <button type="button" class="subtle" data-testid="saved-model-sql-download" :disabled="!savedDependencySql" @click="downloadSavedModelSql">下载 SQL</button>
          </div>
          <p v-if="savedDependencySqlLoading" role="status" class="note">正在生成 {{ savedDependencyResult.table.name }} 的 SQL 预览…</p>
          <p v-else-if="savedDependencySqlUnavailable" role="status" class="note">服务器没有为此模型返回 SQL。</p>
          <p v-else-if="savedDependencySqlBlank" role="status" class="note">服务器为此模型返回了空白 SQL。</p>
          <p v-else-if="!savedDependencySql && !savedDependencySqlError" role="status" class="note">尚未生成 SQL 预览。选择方言后点击“预览 SQL（不执行）”。</p>
          <p v-if="savedDependencySqlError" role="alert" class="error">{{ savedDependencySqlError }}</p>
          <p v-if="savedDependencySqlMessage" role="status" class="note">{{ savedDependencySqlMessage }}</p>
          <pre v-if="savedDependencySql" tabindex="0"><code>{{ savedDependencySql }}</code></pre>
        </section>
        <details v-if="savedDependencyFields.length">
          <summary>字段 · {{ savedDependencyFields.length }}</summary>
          <ul class="saved-model-fields"><li v-for="field in savedDependencyFields" :key="field">{{ field }}</li></ul>
        </details>
        <p v-if="!savedDependencyResult.upstream.length && !savedDependencyResult.downstream.length && !savedDependencyResult.unresolved?.length" class="note" role="status" data-testid="saved-model-dependencies-empty">
          此模型没有上游或下游模型依赖，是一个孤立模型。
        </p>
        <div class="dependency-groups">
          <section aria-labelledby="saved-model-dependencies-upstream-title" data-testid="saved-model-dependencies-upstream">
            <h3 id="saved-model-dependencies-upstream-title">上游模型</h3>
            <ul v-if="savedDependencyResult.upstream.length">
              <li v-for="item in savedDependencyResult.upstream" :key="item.name">
                <button type="button" class="subtle dependency-link" data-testid="saved-model-dependency-link" @click="selectSavedModelDependency(item.name)">{{ item.name }}</button>
                <span class="note">{{ item.layer || '未分层' }} · {{ item.distance === 1 ? '直接上游' : `间隔 ${item.distance} 层` }} · 来源：{{ item.source || '—' }}</span>
              </li>
            </ul>
            <p v-else class="note">没有上游模型。</p>
          </section>
          <section aria-labelledby="saved-model-dependencies-downstream-title" data-testid="saved-model-dependencies-downstream">
            <h3 id="saved-model-dependencies-downstream-title">下游模型</h3>
            <ul v-if="savedDependencyResult.downstream.length">
              <li v-for="item in savedDependencyResult.downstream" :key="item.name">
                <button type="button" class="subtle dependency-link" data-testid="saved-model-dependency-link" @click="selectSavedModelDependency(item.name)">{{ item.name }}</button>
                <span class="note">{{ item.layer || '未分层' }} · {{ item.distance === 1 ? '直接下游' : `间隔 ${item.distance} 层` }} · 来源：{{ item.source || '—' }}</span>
              </li>
            </ul>
            <p v-else class="note">没有下游模型。</p>
          </section>
        </div>
        <div v-if="savedDependencyResult.unresolved?.length" class="note" role="status" data-testid="saved-model-dependencies-unresolved">
          <p>以下来源未匹配到当前版本中的模型，可能是外部源表，也可能是模型引用缺失，因此无法继续展开：</p>
          <ul>
            <li v-for="item in savedDependencyResult.unresolved" :key="`${item.table}-${item.source}`">模型 {{ item.table }} 的来源：{{ item.source }}</li>
          </ul>
        </div>
      </template>
      <p v-else-if="savedDependencyVersionId && savedDependencyBlueprint && !savedDependencyModel && !savedDependencyLoading && !savedDependencyError" role="status" class="note">请选择模型列表中的模型查看依赖详情。</p>
      <p v-else-if="!savedDependencyVersionId && !modelVersionsLoading && modelVersions.length" role="status" class="note">请选择已保存版本以查看模型依赖。</p>
    </section>

    <template v-if="profile">
      <section class="panel" aria-labelledby="review-title">
        <h2 id="review-title">2. 审核 ER 关系与建模蓝图</h2>
        <p>点击表可查看列和相关关系。候选关系来自名称匹配、值集合覆盖或源库声明。</p>
        <StudioGraph
          :nodes="erNodes" :edges="erEdges" :layers="erLayers" :selected="selectedTable"
          label="源表实体关系图" @select="selectedTable = $event"
        />
        <div v-if="activeTable">
          <h3>{{ activeTable.name }} · {{ activeTable.row_count }} 行 · {{ activeTable.kind }}</h3>
          <div v-if="mode === 'csv' && payload?.tables" class="controls">
            <button type="button" class="subtle" :disabled="!!loading || joinBusy" @click="openJoinWorkbench">
              {{ joinBusy ? '正在导入关联数据表…' : '将 CSV 导入关联工作台' }}
            </button>
            <span class="note">会导入本次选择的全部 CSV，并预选前两张表。</span>
          </div>
          <p v-if="joinError" role="alert" class="error">{{ joinError }}</p>
          <p>主键候选：{{ activeTable.primary_key_columns?.join('、') || activeTable.primary_key || '未发现' }}</p>
          <div class="table-wrap"><table>
            <thead><tr><th>字段</th><th>推断类型</th><th>基数</th><th>空值率</th><th>空值</th><th>唯一度</th><th>时间粒度</th><th>值域 / 分布</th></tr></thead>
            <tbody><tr v-for="col in activeTable.columns" :key="col.name"><td>{{ col.name }}</td><td>{{ col.type ?? col.inferred_type ?? '—' }}</td><td>{{ col.cardinality ?? col.distinct_count ?? '—' }}</td><td>{{ percent(col.null_rate) }}</td><td>{{ col.null_count ?? 0 }}</td><td>{{ percent(col.uniqueness) }}</td><td>{{ col.time_grain ?? col.temporal_grain ?? (col.min && col.max ? col.min + ' – ' + col.max : '—') }}</td><td>{{ (col.distribution || []).map(item => item.value + ' × ' + item.count).join('，') || '—' }}</td></tr></tbody>
          </table></div>
        </div>
        <ul v-if="shownRelationships.length" class="relationships">
          <li v-for="edge in shownRelationships" :key="relationKey(edge)">
            <code>{{ edge.source_table }}({{ edge.source_columns?.join(', ') || edge.source_column }})</code> →
            <code>{{ edge.target_table }}({{ edge.target_columns?.join(', ') || edge.target_column }})</code>
            · {{ edge.declared ? '源库声明' : '名称相似 ' + percent(edge.name_similarity) + ' · 值覆盖 ' + percent(edge.inclusion) }}
          </li>
        </ul>
        <p v-else class="note">没有发现{{ selectedTable ? '与此表相关的' : '' }}关系。</p>
        <div class="table-wrap"><table>
          <thead><tr><th>层</th><th>模型</th><th>读取来源</th><th>字段数</th><th v-if="compiled">SQLite 行数</th></tr></thead>
          <tbody><tr v-for="table in modelTables" :key="table.name"><td>{{ table.layer }}</td><td>{{ table.name }}</td><td>{{ table.source }}</td><td>{{ table.columns.length }}</td><td v-if="compiled">{{ compiled.materialized[table.name] ?? '—' }}</td></tr></tbody>
        </table></div>
        <details class="blueprint">
          <summary>编辑蓝图 JSON</summary>
          <label>模型定义<textarea v-model="blueprintText" spellcheck="false" rows="14" aria-describedby="blueprint-help"></textarea></label>
          <p id="blueprint-help" class="note">可审核和调整表、主键、列映射及聚合分组。重命名时请同步修改引用。</p>
        </details>
        <section class="model-dependencies" aria-labelledby="model-dependencies-title" data-testid="model-dependencies-panel">
          <h3 id="model-dependencies-title">模型依赖关系</h3>
          <p class="note">按当前审核中的蓝图，查看所选模型的上游来源和下游影响；点击相关模型可继续追踪。</p>
          <div class="controls">
            <label>模型
              <select v-model="modelDependencyModel" :disabled="!modelDependencyModels.length">
                <option v-for="name in modelDependencyModels" :key="name" :value="name">{{ name }}</option>
              </select>
            </label>
            <span v-if="modelDependencyLoading" class="note" role="status">正在查询模型依赖…</span>
          </div>
          <p v-if="modelDependencyError" class="error" role="alert">
            {{ modelDependencyError }}
            <button type="button" class="subtle" :disabled="modelDependencyLoading || !modelDependencyModel" @click="loadModelDependencies">重试</button>
          </p>
          <ModelDependencyMap :result="modelDependencyResult" heading-tag="h4" @select="selectModelDependency" />
          <template v-if="modelDependencyResult">
            <ModelDependencyMermaid :result="modelDependencyResult" />
            <p class="note">{{ modelDependencyResult.table.name }} · {{ modelDependencyResult.table.layer || '未分层' }} · 来源：{{ modelDependencyResult.table.source || '—' }}</p>
            <p v-if="!modelDependencyResult.upstream.length && !modelDependencyResult.downstream.length && !modelDependencyResult.unresolved?.length" class="note" role="status" data-testid="model-dependencies-empty">
              此模型没有上游或下游模型依赖，是一个孤立模型。
            </p>
            <div class="dependency-groups">
              <section aria-labelledby="model-dependencies-upstream-title" data-testid="model-dependencies-upstream">
                <h4 id="model-dependencies-upstream-title">上游模型</h4>
                <ul v-if="modelDependencyResult.upstream.length">
                  <li v-for="item in modelDependencyResult.upstream" :key="item.name">
                    <button type="button" class="subtle dependency-link" data-testid="model-dependency-link" @click="selectModelDependency(item.name)">{{ item.name }}</button>
                    <span class="note">{{ item.layer || '未分层' }} · {{ item.distance === 1 ? '直接上游' : `间隔 ${item.distance} 层` }} · 来源：{{ item.source || '—' }}</span>
                  </li>
                </ul>
                <p v-else class="note">没有上游模型。</p>
              </section>
              <section aria-labelledby="model-dependencies-downstream-title" data-testid="model-dependencies-downstream">
                <h4 id="model-dependencies-downstream-title">下游模型</h4>
                <ul v-if="modelDependencyResult.downstream.length">
                  <li v-for="item in modelDependencyResult.downstream" :key="item.name">
                    <button type="button" class="subtle dependency-link" data-testid="model-dependency-link" @click="selectModelDependency(item.name)">{{ item.name }}</button>
                    <span class="note">{{ item.layer || '未分层' }} · {{ item.distance === 1 ? '直接下游' : `间隔 ${item.distance} 层` }} · 来源：{{ item.source || '—' }}</span>
                  </li>
                </ul>
                <p v-else class="note">没有下游模型。</p>
              </section>
            </div>
            <div v-if="modelDependencyResult.unresolved?.length" class="note" role="status" data-testid="model-dependencies-unresolved">
              <p>以下来源未匹配到当前蓝图中的模型，可能是外部源表，也可能是模型引用缺失，因此无法继续展开：</p>
              <ul>
                <li v-for="item in modelDependencyResult.unresolved" :key="`${item.table}-${item.source}`">模型 {{ item.table }} 的来源：{{ item.source }}</li>
              </ul>
            </div>
          </template>
          <p v-else-if="!modelDependencyLoading && !modelDependencyError && !modelDependencyModels.length" class="note">当前蓝图没有可选模型。</p>
        </section>
        <div class="controls">
          <a v-if="compiled?.download" :href="compiled.download">下载已落表 SQLite 数据库 ↗</a>
          <button type="button" :disabled="!!loading" @click="compileInput">{{ loading === 'compile' ? '正在编译…' : '编译并执行 SQLite' }}</button>
          <button type="button" class="subtle" :disabled="!!loading || blueprintText === originalBlueprint" @click="blueprintText = originalBlueprint">恢复推断蓝图</button>
        </div>
        <p v-if="compileError" role="alert" class="error">{{ compileError }}</p>
        <p v-if="compiled && blueprintText !== compiledBlueprint" class="note">下面显示上次编译的结果。请重新编译以应用当前编辑。</p>
        <p v-if="compiled" role="status">SQLite 已落表：{{ Object.keys(compiled.materialized).length }} 张。</p>
      </section>
    </template>

    <ModelLineagePanel :blueprint="compiledModel" />

    <section v-if="compiled" class="panel" aria-labelledby="dialect-title">
      <h2 id="dialect-title">3. SQL 方言对比</h2>
      <div class="controls">
        <label>主视图<select v-model="dialect"><option v-for="(label, key) in DIALECTS" :key="key" :value="key">{{ label }}</option></select></label>
        <label>对比视图<select v-model="compareDialect"><option value="">关闭对比</option><option v-for="(label, key) in DIALECTS" :key="key" :value="key">{{ label }}</option></select></label>
      </div>
      <div class="sql-grid" :class="{split: compareDialect}">
        <article v-for="(key, i) in [dialect, compareDialect].filter(Boolean)" :key="i">
          <h3>{{ DIALECTS[key] }}</h3><pre tabindex="0"><code>{{ compiled.sql[key] }}</code></pre>
        </article>
      </div>
    </section>

    <section class="panel" aria-labelledby="model-diff-title">
      <h2 id="model-diff-title">模型版本差异</h2>
      <p>选择两个已保存的模型版本，查看结构和 SQL 的差异。字段重命名不会自动推断，会显示为旧字段删除和新字段新增。</p>
      <div class="controls model-diff-controls">
        <label>变更前版本（左侧）
          <select v-model="modelDiffLeftId" :disabled="modelVersionsLoading || !modelVersions.length">
            <option value="">请选择版本</option>
            <option v-for="version in modelVersions" :key="'left-' + version.id" :value="version.id">{{ versionLabel(version) }}</option>
          </select>
        </label>
        <label>变更后版本（右侧）
          <select v-model="modelDiffRightId" :disabled="modelVersionsLoading || !modelVersions.length">
            <option value="">请选择版本</option>
            <option v-for="version in modelVersions" :key="'right-' + version.id" :value="version.id">{{ versionLabel(version) }}</option>
          </select>
        </label>
        <button type="button" :disabled="modelDiffLoading || modelVersionsLoading || !canCompareModels" @click="loadModelDiff">
          {{ modelDiffLoading ? '正在比较…' : '比较模型版本' }}
        </button>
        <a v-if="modelDiffDownloadHref" :href="modelDiffDownloadHref" download>下载 JSON 差异报告 ↗</a>
        <button v-if="modelDiffResult" type="button" class="subtle" data-testid="field-contract-markdown-download" :disabled="modelDiffBlueprintLoading || !modelDiffModels.length" @click="downloadFieldContractReport('markdown')">下载字段契约 Markdown</button>
        <button v-if="modelDiffResult" type="button" class="subtle" data-testid="field-contract-csv-download" :disabled="modelDiffBlueprintLoading || !modelDiffModels.length" @click="downloadFieldContractReport('csv')">下载字段契约 CSV</button>
        <button type="button" class="subtle" :disabled="modelVersionsLoading" @click="loadModelVersions">刷新版本列表</button>
      </div>
      <p class="note model-diff-direction">比较方向：变更前 {{ modelDiffVersionLabel(modelDiffLeftId) }} → 变更后 {{ modelDiffVersionLabel(modelDiffRightId) }}</p>
      <p v-if="modelVersionsLoading" class="note" role="status">正在加载模型版本…</p>
      <p v-else-if="!modelVersions.length && !modelVersionsError" class="note">暂无模型版本。编译模型后会自动记录一个版本。</p>
      <p v-else-if="modelVersions.length < 2 && !modelVersionsError" class="note" role="status">目前只有一个已保存版本，请先保存另一版本再比较。</p>
      <p v-if="modelVersionsError" class="error" role="alert">{{ modelVersionsError }}</p>
      <p v-if="modelDiffSameVersion" class="error" role="alert">左右版本必须不同。</p>
      <p v-if="modelDiffError" class="error" role="alert">{{ modelDiffError }}</p>
      <div class="controls model-sql-diff-controls">
        <label>SQL 模型
          <select v-model="modelDiffModelName" :disabled="modelDiffBlueprintLoading || !modelDiffModels.length">
            <option value="">请选择模型</option>
            <option v-for="name in modelDiffModels" :key="'sql-diff-' + name" :value="name">{{ name }}</option>
          </select>
        </label>
        <label>SQL 方言
          <select v-model="modelDiffDialect">
            <option v-for="(label, key) in DIALECTS" :key="'diff-' + key" :value="key">{{ label }}</option>
          </select>
        </label>
        <button type="button" :disabled="modelDiffSqlLoading || modelDiffBlueprintLoading || !modelDiffSqlCanRun" @click="loadModelSqlDiff">
          {{ modelDiffSqlLoading ? '正在生成 SQL 差异…' : '比较 SQL' }}
        </button>
      </div>
      <p v-if="modelDiffBlueprintLoading" class="note" role="status">正在读取所选版本的只读蓝图快照…</p>
      <p v-else-if="canCompareModels && modelDiffBlueprintError" class="error" role="alert">{{ modelDiffBlueprintError }}</p>
      <p v-else-if="canCompareModels && !modelDiffModels.length" class="note" role="status">所选版本没有可比较的模型。</p>
      <p v-if="modelDiffSqlError" class="error" role="alert">{{ modelDiffSqlError }}</p>
      <p v-if="modelDiffSqlLoading" class="note" role="status">正在从两个保存的蓝图快照编译 SQL 预览；不会执行 SQL。</p>
      <section v-if="modelDiffSqlResult" class="model-sql-diff" aria-labelledby="model-sql-diff-title" aria-live="polite">
        <h3 id="model-sql-diff-title">{{ modelDiffModelName }} · {{ DIALECTS[modelDiffDialect] }} SQL 差异</h3>
        <p v-if="modelDiffSqlResult.before.status === 'missing-model'" class="note">变更前版本不包含模型「{{ modelDiffModelName }}」。</p>
        <p v-else-if="modelDiffSqlResult.before.status === 'missing-sql'" class="note">变更前版本没有返回 SQL。</p>
        <p v-else-if="modelDiffSqlResult.before.status === 'blank'" class="note">变更前版本返回了空白 SQL。</p>
        <p v-else-if="modelDiffSqlResult.before.status === 'error'" class="error" role="alert">变更前版本 SQL 预览失败：{{ modelDiffSqlResult.before.error }}</p>
        <p v-if="modelDiffSqlResult.after.status === 'missing-model'" class="note">变更后版本不包含模型「{{ modelDiffModelName }}」。</p>
        <p v-else-if="modelDiffSqlResult.after.status === 'missing-sql'" class="note">变更后版本没有返回 SQL。</p>
        <p v-else-if="modelDiffSqlResult.after.status === 'blank'" class="note">变更后版本返回了空白 SQL。</p>
        <p v-else-if="modelDiffSqlResult.after.status === 'error'" class="error" role="alert">变更后版本 SQL 预览失败：{{ modelDiffSqlResult.after.error }}</p>
        <p v-if="modelDiffSqlEqual" class="note">无 SQL 差异。</p>
        <p v-if="modelDiffCompletelyUnchanged" class="note" role="status">两个版本无变化。</p>
        <div v-else-if="modelDiffSqlLines.length" class="sql-line-diff" aria-label="SQL 按行差异">
          <pre><code><span v-for="(line, index) in modelDiffSqlLines" :key="index" :class="'sql-diff-line-' + line.type">{{ line.type === 'added' ? '+ ' : line.type === 'removed' ? '- ' : '  ' }}{{ line.text }}
</span></code></pre>
        </div>
      </section>
      <template v-if="modelDiffResult">
        <p v-if="modelDiffImpactItems.length" class="note">可为新增、删除字段和字段类型变更预览下游影响；新增字段按变更后版本分析，删除和类型变更按变更前版本分析。</p>
        <div class="diff-summary" aria-label="差异摘要">
          <div><strong>{{ modelDiffSummary.added ?? 0 }}</strong><span>新增</span></div>
          <div><strong>{{ modelDiffSummary.removed ?? 0 }}</strong><span>删除</span></div>
          <div><strong>{{ modelDiffSummary.modified ?? 0 }}</strong><span>修改</span></div>
          <div><strong>{{ modelDiffSummary.total ?? 0 }}</strong><span>差异项</span></div>
        </div>
        <section class="field-contract-report" aria-labelledby="field-contract-title" data-testid="field-contract-report">
          <h3 id="field-contract-title">字段契约差异 <small>（{{ modelDiffFieldContracts.length }}）</small></h3>
          <div class="controls field-contract-controls">
            <label for="field-contract-filter">筛选字段契约差异
              <select id="field-contract-filter" v-model="fieldContractFilter" data-testid="field-contract-filter">
                <option value="all">全部变更</option>
                <option value="added">新增字段</option>
                <option value="removed">删除字段</option>
                <option value="type">类型变更</option>
                <option value="nullability">可空性变更</option>
                <option value="description">描述变更</option>
                <option value="source">来源变更</option>
              </select>
            </label>
            <span class="note" role="status">当前显示 {{ filteredFieldContracts.length }} / {{ modelDiffFieldContracts.length }} 项；下载报告包含全部差异。</span>
          </div>
          <p v-if="!modelDiffFieldContracts.length" class="note" role="status">两个版本没有字段契约差异。</p>
          <p v-else-if="!filteredFieldContracts.length" class="note" role="status">此筛选条件下没有字段契约差异。</p>
          <div v-else class="table-wrap">
            <table data-testid="field-contract-table">
              <caption class="sr-only">字段契约变更前后类型、可空性、描述和来源对比</caption>
              <thead>
                <tr><th scope="col">模型表</th><th scope="col">字段</th><th scope="col">变更</th><th scope="col">变更内容</th><th scope="col">变更前类型</th><th scope="col">变更前可空</th><th scope="col">变更前描述</th><th scope="col">变更前来源</th><th scope="col">变更后类型</th><th scope="col">变更后可空</th><th scope="col">变更后描述</th><th scope="col">变更后来源</th></tr>
              </thead>
              <tbody>
                <tr v-for="row in filteredFieldContracts" :key="`${row.table}.${row.field}`">
                  <td>{{ row.table || '—' }}</td>
                  <td>{{ row.field || '—' }}</td>
                  <td>{{ fieldContractChangeLabel(row.change) }}</td>
                  <td>{{ fieldContractChangeTypes(row).join('、') || '—' }}</td>
                  <td>{{ fieldContractValue(row.before, 'type') }}</td>
                  <td>{{ fieldContractValue(row.before, 'nullable') }}</td>
                  <td>{{ fieldContractValue(row.before, 'description') }}</td>
                  <td>{{ fieldContractValue(row.before, 'source') }}</td>
                  <td>{{ fieldContractValue(row.after, 'type') }}</td>
                  <td>{{ fieldContractValue(row.after, 'nullable') }}</td>
                  <td>{{ fieldContractValue(row.after, 'description') }}</td>
                  <td>{{ fieldContractValue(row.after, 'source') }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </section>
        <nav v-if="modelDiffSummary.total" class="diff-index" aria-label="差异项定位">
          <template v-for="section in modelDiffSections" :key="section.key">
            <div v-if="section.items.length">
              <h3>{{ section.label }}</h3>
              <ul>
                <li v-for="(item, index) in section.items" :key="diffItemKey(section.key, item)">
                  <a :href="'#' + diffItemId(section.key, index)" @click.prevent="locateDiffItem(section.key, index)">{{ diffChangeLabel(section.key, item.change) }} · {{ diffIdentity(item) }}</a>
                </li>
              </ul>
            </div>
          </template>
        </nav>
        <div class="diff-groups">
          <article v-for="section in modelDiffSections" :key="section.key" class="diff-group">
            <h3>{{ section.label }} <small>({{ section.items.length }})</small></h3>
            <p v-if="!section.items.length" class="note">没有差异。</p>
            <div v-for="(item, index) in section.items" :id="diffItemId(section.key, index)" :key="diffItemKey(section.key, item)" class="diff-item" tabindex="-1" role="group" :aria-label="diffChangeLabel(section.key, item.change) + ' · ' + diffIdentity(item)">
              <div class="diff-item-heading">
                <span class="change-badge" :class="'change-' + item.change">{{ diffChangeLabel(section.key, item.change) }}</span>
                <strong>{{ diffIdentity(item) }}</strong>
              </div>
              <p v-if="item.changed_properties?.length" class="note">变更字段：{{ item.changed_properties.join('、') }}</p>
              <div v-if="section.key === 'fields' && modelDiffImpactChange(item)" class="diff-impact-preview">
                <button type="button" class="subtle" :disabled="modelDiffLoading || modelDiffImpactState(item).loading" @click="loadModelDiffImpact(item)">
                  {{ modelDiffImpactState(item).loading ? '正在分析下游影响…' : modelDiffImpactState(item).result ? '重新分析下游影响' : '预览下游影响' }}
                </button>
                <span class="note">{{ modelDiffImpactChange(item).versionSide === 'after' ? '按变更后版本分析' : '按变更前版本分析' }}</span>
                <p v-if="modelDiffImpactState(item).error" class="error" role="alert">{{ modelDiffImpactState(item).error }}</p>
                <div v-if="modelDiffImpactState(item).result" class="diff-impact-result" aria-live="polite">
                  <strong>{{ columnImpactStatusLabel(modelDiffImpactState(item).result.status) }}</strong>
                  <template v-if="modelDiffImpactState(item).result.impacted_assets?.length">
                    <p>发现 {{ modelDiffImpactState(item).result.impacted_assets.length }} 条下游字段引用：</p>
                    <ul>
                      <li v-for="(asset, assetIndex) in modelDiffImpactState(item).result.impacted_assets" :key="`${asset.location || asset.field || 'asset'}-${assetIndex}`">
                        <strong>{{ asset.location || asset.field || '未知字段' }}</strong>
                        <span v-if="asset.formula"> · 公式 <code>{{ asset.formula }}</code></span>
                        <span v-if="asset.path?.length"> · 路径 <code>{{ asset.path.join(' → ') }}</code></span>
                      </li>
                    </ul>
                  </template>
                  <p v-else-if="modelDiffImpactState(item).result.status === 'no_impact'">没有找到引用此字段的下游模型字段。</p>
                  <p v-else-if="modelDiffImpactState(item).result.status === 'missing_field'">旧版中找不到此字段，无法分析下游影响。</p>
                  <template v-else-if="modelDiffImpactState(item).result.cycle_edges?.length">
                    <p>分析发现循环依赖；以下循环边已跳过重复遍历：</p>
                    <ul><li v-for="(edge, edgeIndex) in modelDiffImpactState(item).result.cycle_edges" :key="edgeIndex"><code>{{ edge.source || edge[0] }}</code> → <code>{{ edge.target || edge[1] }}</code></li></ul>
                  </template>
                </div>
              </div>
              <div class="diff-values">
                <div v-if="item.change !== 'added'">
                  <span class="diff-value-label">{{ item.change === 'removed' ? '旧版定义' : '变更前' }}</span>
                  <pre>{{ formatDiffValue(item.before) }}</pre>
                </div>
                <div v-if="item.change !== 'removed'">
                  <span class="diff-value-label">变更后</span>
                  <pre>{{ formatDiffValue(item.after) }}</pre>
                </div>
              </div>
            </div>
          </article>
        </div>
      </template>
    </section>

    <section ref="lineagePanel" class="panel" aria-labelledby="lineage-title" data-testid="lineage-panel">
      <h2 id="lineage-title">字段级血缘与变更影响</h2>
      <p>点击任一字段，查看所有上游来源、下游影响与计算公式。</p>
      <div class="controls">
        <button class="subtle" :disabled="lineageLoading" @click="loadExample">查看电商 ADS 指标示例</button>
        <button v-if="compiled && (exampleLineage || savedLineage)" class="subtle" @click="showImportLineage">返回本次导入的血缘</button>
        <button v-if="selectedField" class="subtle" @click="clearLineageSelection">清除高亮</button>
      </div>
      <p v-if="lineageError" class="error" role="alert">{{ lineageError }}</p>
      <p v-if="lineageEdges.length || savedLineage" class="note" data-testid="lineage-context">{{ lineageViewLabel }}</p>
      <div v-if="lineageEdges.length" ref="lineageGraph">
        <StudioGraph :nodes="lineageNodes" :edges="lineageEdges" :layers="LAYERS" :selected="selectedField" label="分层字段级血缘图" @select="selectLineageField" />
      </div>
      <p v-else-if="savedLineage" class="note">此保存版本没有可绘制的字段血缘边；可从字段说明书选择字段，查看未解析来源和空路径说明。</p>
      <p v-else class="note">导入编译后查看当前模型的血缘，或加载内置电商示例。</p>
      <div v-if="selectedField" class="impact" aria-live="polite">
        <h3>{{ selectedField }}</h3>
        <h4>上游来源</h4>
        <ul v-if="displayedUpstreamSources.length" class="lineage-sources">
          <li v-for="(source, index) in displayedUpstreamSources" :key="`${source.target || 'target'}-${source.reference || source.source || 'source'}-${index}`">
            <template v-if="source.resolved">
              来源模型 <code>{{ source.model }}</code> · 字段 <code>{{ source.field }}</code>
              <button v-if="source.source" type="button" class="subtle" :disabled="lineageNavigationLoading" @click="selectLineageSource(source.source)">在图中查看此来源</button>
            </template>
            <template v-else>
              <strong class="lineage-unresolved">未解析来源</strong>
              <code v-if="source.reference">{{ source.reference }}</code>
              <code v-else-if="source.source">{{ [source.source, source.source_column].filter(Boolean).join('.') }}</code>
              <span v-if="source.reason" class="note">{{ unresolvedLineageReason(source.reason) }}</span>
            </template>
            <p v-if="source.expression !== undefined && source.expression !== null" class="note">原始公式 / 表达式：<code>{{ formatLineageExpression(source.expression) }}</code></p>
          </li>
        </ul>
        <p v-else class="note">没有可展示的上游来源。</p>
        <p v-if="lineageNavigationLoading" class="note" role="status">正在查找来源字段所在的已保存版本…</p>
        <p v-if="lineageNavigationError" class="error" role="alert">{{ lineageNavigationError }}</p>
        <p class="note">每个可达的上游起点和下游终点各展示一条最短完整路径，不枚举所有分支路径。</p>
        <div class="lineage-paths" aria-label="字段完整血缘路径">
          <section data-testid="lineage-upstream-paths" aria-labelledby="lineage-upstream-paths-title">
            <h4 id="lineage-upstream-paths-title">完整上游路径</h4>
            <ol v-if="trace.upstreamPaths.length">
              <li v-for="(path, index) in trace.upstreamPaths" :key="`upstream-${index}`">
                <code class="lineage-path-text">{{ path.fields.join(' → ') }}</code>
                <button type="button" class="subtle" data-testid="lineage-copy-path" @click="copyLineagePath(path.fields, 'upstream')">复制路径</button>
              </li>
            </ol>
            <p v-else class="note">没有可展开至上游起点的完整路径，请参考上方来源说明与下方关联。</p>
          </section>
          <section data-testid="lineage-downstream-paths" aria-labelledby="lineage-downstream-paths-title">
            <h4 id="lineage-downstream-paths-title">完整下游路径</h4>
            <ol v-if="trace.downstreamPaths.length">
              <li v-for="(path, index) in trace.downstreamPaths" :key="`downstream-${index}`">
                <code class="lineage-path-text">{{ path.fields.join(' → ') }}</code>
                <button type="button" class="subtle" data-testid="lineage-copy-path" @click="copyLineagePath(path.fields, 'downstream')">复制路径</button>
              </li>
            </ol>
            <p v-else class="note">没有可展开至下游终点的完整路径，请参考下方关联。</p>
          </section>
        </div>
        <p v-if="lineageCopyMessage" class="note" role="status" data-testid="lineage-copy-status">{{ lineageCopyMessage }}</p>
        <p v-if="lineageCopyError" class="error" role="alert" data-testid="lineage-copy-error">{{ lineageCopyError }}</p>
        <p>下游 {{ trace.downstream.length }} 个字段：{{ trace.downstream.join('、') || '无' }}</p>
        <ul><li v-for="(edge, i) in trace.edges" :key="i"><code>{{ edge.source }}</code> → <code>{{ edge.target }}</code><template v-if="edge.formula"> · <code>{{ edge.formula }}</code></template></li></ul>
      </div>
      <form class="column-impact-query" @submit.prevent="loadColumnImpact">
        <h3>查询已保存版本的字段变更影响</h3>
        <div class="controls">
          <label>模型版本
            <select v-model="columnImpactVersionId" :disabled="modelVersionsLoading || !modelVersions.length || columnImpactLoading">
              <option value="">请选择版本</option>
              <option v-for="version in modelVersions" :key="'impact-' + version.id" :value="version.id">{{ versionLabel(version) }}</option>
            </select>
          </label>
          <label>模型表
            <select v-model="columnImpactTable" :disabled="columnImpactBlueprintLoading || !columnImpactTables.length || columnImpactLoading">
              <option value="">请选择模型表</option>
              <option v-for="table in columnImpactTables" :key="table.name" :value="table.name">{{ table.name }}</option>
            </select>
          </label>
          <label>字段
            <select v-model="columnImpactField" :disabled="columnImpactBlueprintLoading || !columnImpactFields.length || columnImpactLoading">
              <option value="">请选择字段</option>
              <option v-for="field in columnImpactFields" :key="field" :value="field">{{ field }}</option>
            </select>
          </label>
          <label>变更类型
            <select v-model="columnImpactChange" :disabled="columnImpactLoading">
              <option value="removed">删除字段</option>
              <option value="renamed">重命名字段</option>
              <option value="type_incompatible">修改字段类型</option>
            </select>
          </label>
          <label v-if="columnImpactChange === 'renamed'">新字段名
            <input v-model.trim="columnImpactNewName" required :disabled="columnImpactLoading" autocomplete="off">
          </label>
          <label v-if="columnImpactChange === 'type_incompatible'">新字段类型
            <input v-model.trim="columnImpactNewType" required :disabled="columnImpactLoading" placeholder="例如 VARCHAR" autocomplete="off">
          </label>
          <button type="submit" :disabled="columnImpactLoading || columnImpactBlueprintLoading || !columnImpactCanRun">
            {{ columnImpactLoading ? '正在分析…' : '查询变更影响' }}
          </button>
        </div>
        <p v-if="columnImpactBlueprintLoading" class="note" role="status">正在读取所选版本的模型字段…</p>
        <p v-if="columnImpactBlueprintError" class="error" role="alert">{{ columnImpactBlueprintError }}</p>
        <p v-if="columnImpactError" class="error" role="alert">{{ columnImpactError }}</p>
      </form>
      <div v-if="columnImpactResult" class="impact column-impact-result" aria-live="polite">
        <h3>{{ columnImpactStatusLabel(columnImpactResult.status) }}</h3>
        <p v-if="columnImpactSourceLabel">变更字段：<code>{{ columnImpactSourceLabel }}</code></p>
        <p v-if="columnImpactResult.change">变更类型：{{ columnImpactChangeLabel(columnImpactResult.change) }}</p>
        <template v-if="columnImpactGroups.length">
          <p>涉及 {{ columnImpactGroups.length }} 个模型、{{ columnImpactResult.impacted_assets?.length || 0 }} 条字段引用：</p>
          <section v-for="group in columnImpactGroups" :key="group.model" class="impact-model-group">
            <h4>{{ group.model }} <small>（{{ group.items.length }}）</small></h4>
            <ul>
              <li v-for="(item, index) in group.items" :key="`${item.field || item.location || 'field'}-${index}`">
                <strong>{{ item.field || item.location || '未知字段' }}</strong>
                <span v-if="item.location && item.location !== item.field"> · 位置 <code>{{ item.location }}</code></span>
                <span v-if="item.formula"> · 公式 <code>{{ item.formula }}</code></span>
                <span v-if="item.path?.length"> · 路径 <code>{{ item.path.join(' → ') }}</code></span>
              </li>
            </ul>
          </section>
        </template>
        <p v-else-if="columnImpactResult.status === 'no_impact'">没有找到引用此字段的下游模型字段。</p>
        <p v-else-if="columnImpactResult.status === 'missing_field'">所选版本中找不到该字段，请重新选择模型表和字段。</p>
        <p v-else-if="columnImpactResult.status === 'cycle'">分析发现循环依赖；遍历已跳过重复字段以避免重复结果。</p>
        <div v-if="columnImpactCycleEdges.length" class="impact-cycle">
          <h4>循环依赖边</h4>
          <ul><li v-for="(edge, index) in columnImpactCycleEdges" :key="index"><code>{{ edge.source || edge[0] }}</code> → <code>{{ edge.target || edge[1] }}</code><template v-if="edge.formula"> · <code>{{ edge.formula }}</code></template></li></ul>
        </div>
      </div>
    </section>

    <section class="panel" aria-labelledby="scd-title">
      <h2 id="scd-title">SCD Type 2 时间点快照</h2>
      <p>按顺序提交两次维度变更。时间使用带时区的 ISO 8601 值，例如 <code>2025-06-01T00:00:00Z</code>。</p>
      <form @submit.prevent="loadSnapshot">
        <div class="controls">
          <label>业务键列<input v-model.trim="scdKey" required></label>
          <label>查询时间<input v-model.trim="asOf" required placeholder="2025-06-01T00:00:00Z"></label>
          <button type="button" class="subtle" @click="loadScdExample">填入示例</button>
        </div>
        <div class="batch-grid">
          <fieldset v-for="(batch, i) in batches" :key="i">
            <legend>批次 {{ i + 1 }}</legend>
            <label>生效时间<input v-model.trim="batch.at" required placeholder="2025-06-01T00:00:00Z"></label>
            <label>导入 CSV 文件<input type="file" accept=".csv" @change="loadBatch($event.target.files[0], i)"></label>
            <label>CSV 内容<textarea v-model="batch.csv" required rows="4" spellcheck="false"></textarea></label>
          </fieldset>
        </div>
        <div class="controls"><button :disabled="scdBusy || batchLoading.some(Boolean)">{{ scdBusy ? '正在查询…' : '加载批次并查询' }}</button></div>
      </form>
      <p v-if="scdError" role="alert" class="error">{{ scdError }}</p>
      <template v-if="scdResult">
        <h3>{{ queriedAt }} 快照 · {{ scdResult.snapshot.length }} 行</h3>
        <StudioRows :rows="scdResult.snapshot" />
        <details open><summary>全部历史 · {{ scdResult.history.length }} 行</summary><StudioRows :rows="scdResult.history" /></details>
      </template>
    </section>
  </main>
</template>

<script setup>
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import StudioGraph from '../components/StudioGraph.vue'
import StudioRows from '../components/StudioRows.vue'
import ModelDependencyMap from '../components/ModelDependencyMap.vue'
import ModelDependencyMermaid from '../components/ModelDependencyMermaid.vue'
import ModelLineagePanel from '../components/ModelLineagePanel.vue'
import {
  DIALECTS, LAYERS, MAX_UPLOAD_BYTES, importPayload, parseBlueprint, traceField, studioRequest,
  makeLineageNodes, findUniqueSavedLineageMatch, fieldContractChangeLabel, fieldContractChangeTypes,
  fieldContractValue, filterFieldContracts, formatFieldContractMarkdown, formatFieldContractCsv,
} from '../utils/studio.js'

const mode = ref('csv')
const route = useRoute()
const router = useRouter()
const files = ref([])
const profile = ref(null)
const payload = ref(null)
const originalBlueprint = ref('')
const blueprintText = ref('')
const compiled = ref(null)
const compiledBlueprint = ref('')
const compiledModel = ref(null)
const loading = ref('')
const joinBusy = ref(false)
const joinError = ref('')
const error = ref('')
const compileError = ref('')
const previewSource = ref('current')
const previewModel = ref('')
const previewDialect = ref('sqlite')
const previewSql = ref('')
const previewSqlState = ref('')
const previewLoading = ref(false)
const previewError = ref('')
const previewMessage = ref('')
const previewSavedBlueprint = ref(null)
const previewSavedBlueprintLoading = ref(false)
const previewSavedBlueprintError = ref('')
const queryVersionId = ref('')
const queryVersionBlueprint = ref(null)
const queryVersionLoading = ref(false)
const queryVersionError = ref('')
const queryModel = ref('')
const querySql = ref('')
const queryLimit = ref(100)
const queryResult = ref(null)
const queryLoading = ref(false)
const queryError = ref('')
const savedDependencyVersionId = ref('')
const savedDependencyBlueprint = ref(null)
const savedDependencyDetail = ref(null)
const savedDependencyBlueprintLoading = ref(false)
const savedDependencyBlueprintError = ref('')
const savedDependencyModel = ref('')
const savedDependencyLineageError = ref('')
const savedDependencyOpenTarget = ref(null)
const savedDependencyResult = ref(null)
const savedDependencyLoading = ref(false)
const savedDependencyError = ref('')
const savedDependencySqlDialect = ref('sqlite')
const savedDependencySql = ref('')
const savedDependencySqlLoading = ref(false)
const savedDependencySqlError = ref('')
const savedDependencySqlMessage = ref('')
const savedDependencySqlUnavailable = ref(false)
const savedDependencySqlBlank = ref(false)
const savedDependencyTestResult = ref(null)
const savedDependencyTestResultsLoading = ref(false)
const savedDependencyTestResultsError = ref('')
const savedModelDependenciesPanel = ref(null)
const modelDependencyModel = ref('')
const modelDependencyResult = ref(null)
const modelDependencyLoading = ref(false)
const modelDependencyError = ref('')
const selectedTable = ref('')
const selectedField = ref('')
const lineageGraph = ref(null)
const lineagePanel = ref(null)
const exampleLineage = ref(null)
const savedLineage = ref(null)
const lineageLoading = ref(false)
const lineageError = ref('')
const lineageNavigationLoading = ref(false)
const lineageNavigationError = ref('')
const lineageCopyMessage = ref('')
const lineageCopyError = ref('')
const modelVersions = ref([])
const modelVersionsLoading = ref(false)
const modelVersionsError = ref('')
const columnImpactVersionId = ref('')
const columnImpactBlueprint = ref(null)
const columnImpactBlueprintLoading = ref(false)
const columnImpactBlueprintError = ref('')
const columnImpactTable = ref('')
const columnImpactField = ref('')
const columnImpactChange = ref('removed')
const columnImpactNewName = ref('')
const columnImpactNewType = ref('')
const columnImpactLoading = ref(false)
const columnImpactError = ref('')
const columnImpactResult = ref(null)
const modelDiffLeftId = ref('')
const modelDiffRightId = ref('')
const modelDiffResult = ref(null)
const modelDiffLoading = ref(false)
const modelDiffError = ref('')
const modelDiffLeftBlueprint = ref(null)
const modelDiffRightBlueprint = ref(null)
const modelDiffBlueprintLoading = ref(false)
const modelDiffBlueprintError = ref('')
const modelDiffModelName = ref('')
const modelDiffDialect = ref('sqlite')
const modelDiffSqlResult = ref(null)
const modelDiffSqlLoading = ref(false)
const modelDiffSqlError = ref('')
const modelDiffImpactStates = ref({})
const fieldContractFilter = ref('all')
let importVersion = 0
let exampleVersion = 0
let lineageNavigationRequest = 0
let lineageCopyRequest = 0
let handoffVersion = 0
let modelVersionsRequest = 0
let modelDiffRequest = 0
let modelDiffBlueprintRequest = 0
let modelDiffSqlRequest = 0
let modelDiffImpactGeneration = 0
const modelDiffImpactRequests = new Map()
let columnImpactBlueprintRequest = 0
let columnImpactRequest = 0
let previewRequest = 0
let previewSavedBlueprintRequest = 0
let queryVersionRequest = 0
let queryRequest = 0
let modelDependencyRequest = 0
let savedDependencyBlueprintRequest = 0
let savedDependencyRequest = 0
let savedDependencySqlRequest = 0
let savedDependencyTestResultsRequest = 0

const erLayers = ['维度', '事实', '未分类']
const erNodes = computed(() => (profile.value?.tables || []).map(table => ({
  id: table.name, label: table.name, layer: table.kind === 'dimension' ? erLayers[0] : table.kind === 'fact' ? erLayers[1] : erLayers[2],
})))
const relationships = computed(() => profile.value?.relationships || [])
const relationKey = edge => JSON.stringify([edge.source_table, edge.source_columns ?? edge.source_column, edge.target_table, edge.target_columns ?? edge.target_column])
const erEdges = computed(() => relationships.value.flatMap(edge => {
  const source = edge.source_table, target = edge.target_table
  const direct = {source, target}
  return source === target ? [direct] : [{source, target}, {source: target, target: source}]
}))
const activeTable = computed(() => profile.value?.tables.find(table => table.name === selectedTable.value))
const shownRelationships = computed(() => selectedTable.value
  ? relationships.value.filter(edge => [edge.source_table, edge.target_table].includes(selectedTable.value)) : relationships.value)
const modelTables = computed(() => {
  if (compiledModel.value) return compiledModel.value.tables
  try { return JSON.parse(originalBlueprint.value).tables || [] } catch { return [] }
})
const currentBlueprint = computed(() => {
  if (!blueprintText.value.trim()) return null
  try { return parseBlueprint(blueprintText.value) } catch { return null }
})
const previewBlueprint = computed(() => {
  if (previewSource.value === 'current') return currentBlueprint.value
  return previewSavedBlueprint.value?.source === previewSource.value
    ? previewSavedBlueprint.value.blueprint : null
})
const previewBlueprintError = computed(() => {
  if (previewSource.value !== 'current') return ''
  if (!blueprintText.value.trim()) return ''
  try {
    parseBlueprint(blueprintText.value)
    return ''
  } catch (exception) {
    return exception.message || '当前蓝图无法解析。'
  }
})
const previewSourceError = computed(() => previewSource.value === 'current' ? '' : previewSavedBlueprintError.value)
const previewModels = computed(() => Array.isArray(previewBlueprint.value?.tables)
  ? previewBlueprint.value.tables.map(table => table?.name).filter(name => typeof name === 'string' && name)
  : [])
const modelDependencyModels = computed(() => currentBlueprint.value?.tables
  .map(table => table?.name).filter(name => typeof name === 'string' && name) || [])
const queryModels = computed(() => Array.isArray(queryVersionBlueprint.value?.tables)
  ? queryVersionBlueprint.value.tables.map(table => table?.name).filter(name => typeof name === 'string' && name)
  : [])
const savedDependencyModels = computed(() => Array.isArray(savedDependencyBlueprint.value?.tables)
  ? savedDependencyBlueprint.value.tables.map(table => table?.name).filter(name => typeof name === 'string' && name)
  : [])
const savedDependencyFields = computed(() => {
  const table = savedDependencyResult.value?.table
  if (!Array.isArray(table?.columns)) return []
  return table.columns.map(column => typeof column === 'string' ? column : column?.name)
    .filter(name => typeof name === 'string' && name)
})
const savedModelDictionaryTable = computed(() => savedDependencyBlueprint.value?.tables
  ?.find(table => table?.name === savedDependencyModel.value) || null)
const savedModelDictionaryFields = computed(() => {
  const columns = savedModelDictionaryTable.value?.columns
  if (!Array.isArray(columns)) return []
  return columns.map(column => {
    const field = typeof column === 'string' ? column : column?.name
    if (typeof field !== 'string' || !field) return null
    const type = typeof column === 'object' && column !== null
      ? column.type ?? column.data_type ?? column.inferred_type
      : null
    const description = typeof column === 'object' && column !== null
      ? column.description ?? column.business_description ?? column.comment
      : null
    return {
      name: field,
      type: typeof type === 'string' && type.trim() ? type.trim() : '未标注',
      description: typeof description === 'string' ? description.trim() : '',
    }
  }).filter(Boolean)
})
const lineageEdges = computed(() => exampleLineage.value || savedLineage.value?.lineage || compiled.value?.lineage || [])
const lineageModelTables = computed(() => exampleLineage.value ? [] : savedLineage.value?.blueprint?.tables || compiledModel.value?.tables || [])
const lineageNodes = computed(() => makeLineageNodes(lineageEdges.value, lineageModelTables.value))
const trace = computed(() => traceField(lineageEdges.value, selectedField.value))
const lineageViewLabel = computed(() => {
  if (exampleLineage.value) return '当前：电商指标示例'
  if (savedLineage.value) return `当前：已保存的模型版本 ${savedLineage.value.version?.id || ''}`
  return '当前：本次导入的模型'
})
const unresolvedLineage = computed(() => {
  if (exampleLineage.value) return []
  return savedLineage.value?.unresolved_lineage || compiled.value?.unresolved_lineage || []
})
const displayedUpstreamSources = computed(() => {
  const upstreamFields = new Set([
    selectedField.value,
    ...trace.value.upstreamSources.flatMap(source => [source.source, source.target]),
  ])
  const unresolved = unresolvedLineage.value
    .filter(item => item && upstreamFields.has(item.target))
    .map(item => ({...item, resolved: false}))
  return [...trace.value.upstreamSources, ...unresolved]
})
const columnImpactTables = computed(() => Array.isArray(columnImpactBlueprint.value?.tables)
  ? columnImpactBlueprint.value.tables.filter(table => table && typeof table.name === 'string') : [])
const columnImpactFields = computed(() => {
  const table = columnImpactTables.value.find(item => item.name === columnImpactTable.value)
  if (!Array.isArray(table?.columns)) return []
  return table.columns.map(column => typeof column === 'string' ? column : column?.name)
    .filter(field => typeof field === 'string' && field)
})
const columnImpactCanRun = computed(() => hasModelVersion(columnImpactVersionId.value)
  && !!columnImpactTable.value && !!columnImpactField.value
  && (columnImpactChange.value !== 'renamed' || !!columnImpactNewName.value)
  && (columnImpactChange.value !== 'type_incompatible' || !!columnImpactNewType.value))
const columnImpactSourceLabel = computed(() => {
  const source = columnImpactResult.value?.source_field
  if (typeof source === 'string') return source
  if (!source || typeof source !== 'object') return ''
  return source.id || [source.table, source.field].filter(Boolean).join('.')
})
const columnImpactGroups = computed(() => {
  const grouped = new Map()
  const assets = Array.isArray(columnImpactResult.value?.impacted_assets) ? columnImpactResult.value.impacted_assets : []
  for (const asset of assets) {
    if (!asset || typeof asset !== 'object') continue
    const location = typeof asset.location === 'string' ? asset.location : ''
    const fallbackModel = location.includes('.') ? location.slice(0, location.lastIndexOf('.')) : ''
    const model = asset.model || fallbackModel || '其他模型'
    if (!grouped.has(model)) grouped.set(model, [])
    grouped.get(model).push(asset)
  }
  return [...grouped].sort(([left], [right]) => left.localeCompare(right)).map(([model, items]) => ({model, items}))
})
const columnImpactCycleEdges = computed(() => Array.isArray(columnImpactResult.value?.cycle_edges)
  ? columnImpactResult.value.cycle_edges : [])
const dialect = ref('sqlite')
const compareDialect = ref('doris')
const percent = number => Number.isFinite(number) ? (100 * number).toFixed(1) + '%' : '—'
const modelDiffSummary = computed(() => modelDiffResult.value?.diff?.summary || {})
const modelDiffFieldContracts = computed(() => Array.isArray(modelDiffResult.value?.diff?.field_contracts)
  ? modelDiffResult.value.diff.field_contracts : [])
const filteredFieldContracts = computed(() => filterFieldContracts(modelDiffFieldContracts.value, fieldContractFilter.value))
const modelDiffSections = computed(() => [
  {key: 'tables', label: '模型表差异', items: modelDiffResult.value?.diff?.tables || []},
  {key: 'fields', label: '字段差异', items: modelDiffResult.value?.diff?.fields || []},
  {key: 'relationships', label: '关系差异', items: modelDiffResult.value?.diff?.relationships || []},
])
const modelDiffImpactItems = computed(() => modelDiffSections.value
  .find(section => section.key === 'fields')?.items.filter(item => modelDiffImpactChange(item)) || [])
const modelDiffSameVersion = computed(() => hasModelVersion(modelDiffLeftId.value) && hasModelVersion(modelDiffRightId.value)
  && String(modelDiffLeftId.value) === String(modelDiffRightId.value))
const canCompareModels = computed(() => hasModelVersion(modelDiffLeftId.value)
  && hasModelVersion(modelDiffRightId.value) && !modelDiffSameVersion.value)
const modelDiffModels = computed(() => [...new Set([
  ...(modelDiffLeftBlueprint.value?.tables || []).map(table => table?.name),
  ...(modelDiffRightBlueprint.value?.tables || []).map(table => table?.name),
].filter(name => typeof name === 'string' && name))].sort((left, right) => left.localeCompare(right)))
const modelDiffSqlCanRun = computed(() => canCompareModels.value
  && !modelDiffBlueprintLoading.value && !modelDiffBlueprintError.value
  && modelDiffModels.value.includes(modelDiffModelName.value))
const modelDiffSqlEqual = computed(() => modelDiffSqlResult.value?.before.status === 'ok'
  && modelDiffSqlResult.value?.after.status === 'ok'
  && modelDiffSqlResult.value.before.sql === modelDiffSqlResult.value.after.sql)
const modelDiffSqlLines = computed(() => {
  if (!modelDiffSqlResult.value || modelDiffSqlEqual.value
    || modelDiffSqlResult.value.before.status !== 'ok' || modelDiffSqlResult.value.after.status !== 'ok') return []
  return diffSqlLines(modelDiffSqlResult.value.before.sql, modelDiffSqlResult.value.after.sql)
})
const modelDiffCompletelyUnchanged = computed(() => modelDiffSqlEqual.value
  && Number(modelDiffSummary.value.total) === 0)
const modelDiffDownloadHref = computed(() => modelDiffResult.value && canCompareModels.value
  ? `/api/demo/v2/model-diff/${encodeURIComponent(modelDiffLeftId.value)}/${encodeURIComponent(modelDiffRightId.value)}.json`
  : '')

watch([selectedField, lineageEdges], () => {
  lineageCopyRequest++
  lineageCopyMessage.value = ''
  lineageCopyError.value = ''
}, {flush: 'sync'})

watch(modelDiffModels, models => {
  if (!models.length) return
  if (!models.includes(modelDiffModelName.value)) modelDiffModelName.value = models[0] || ''
}, {flush: 'sync'})

watch([modelDiffLeftId, modelDiffRightId], async () => {
  const request = ++modelDiffBlueprintRequest
  modelDiffLeftBlueprint.value = null
  modelDiffRightBlueprint.value = null
  modelDiffBlueprintError.value = ''
  modelDiffBlueprintLoading.value = false
  if (!canCompareModels.value) return
  if (!modelVersions.value.some(version => String(version.id) === String(modelDiffLeftId.value))
    || !modelVersions.value.some(version => String(version.id) === String(modelDiffRightId.value))) {
    modelDiffBlueprintError.value = '所选模型版本已不存在，请刷新版本列表后重新选择。'
    return
  }

  modelDiffBlueprintLoading.value = true
  const loadBlueprint = async versionId => {
    const detail = await responseValue(
      await fetch(`/api/demo/v2/model-versions/${encodeURIComponent(versionId)}`),
      '读取模型版本失败',
    )
    const storedBlueprint = detail.blueprint || detail.version?.blueprint
    if (!storedBlueprint) throw new Error('模型版本没有可用的蓝图。')
    return parseBlueprint(JSON.stringify(storedBlueprint))
  }
  try {
    const [leftBlueprint, rightBlueprint] = await Promise.all([
      loadBlueprint(modelDiffLeftId.value),
      loadBlueprint(modelDiffRightId.value),
    ])
    if (request !== modelDiffBlueprintRequest) return
    modelDiffLeftBlueprint.value = leftBlueprint
    modelDiffRightBlueprint.value = rightBlueprint
  } catch (exception) {
    if (request === modelDiffBlueprintRequest) {
      modelDiffBlueprintError.value = exception.message || '读取模型版本失败。'
    }
  } finally {
    if (request === modelDiffBlueprintRequest) modelDiffBlueprintLoading.value = false
  }
}, {flush: 'sync'})

watch([modelDiffModelName, modelDiffDialect], () => {
  modelDiffSqlRequest++
  modelDiffSqlResult.value = null
  modelDiffSqlError.value = ''
  modelDiffSqlLoading.value = false
}, {flush: 'sync'})

watch(previewModels, models => {
  if (!models.includes(previewModel.value)) previewModel.value = models[0] || ''
}, {flush: 'sync'})

watch(previewSource, async source => {
  const request = ++previewSavedBlueprintRequest
  previewSavedBlueprint.value = null
  previewSavedBlueprintError.value = ''
  previewSavedBlueprintLoading.value = false
  if (source === 'current') return

  const versionId = source.slice('saved:'.length)
  if (!versionId || !modelVersions.value.some(version => String(version.id) === versionId)) {
    previewSavedBlueprintError.value = '所选模型版本已不存在，请刷新版本列表后重新选择。'
    return
  }

  previewSavedBlueprintLoading.value = true
  try {
    const detail = await responseValue(
      await fetch(`/api/demo/v2/model-versions/${encodeURIComponent(versionId)}`),
      '读取模型版本失败',
    )
    if (request !== previewSavedBlueprintRequest) return
    const storedBlueprint = detail.blueprint || detail.version?.blueprint
    if (!storedBlueprint) throw new Error('模型版本没有可用的蓝图。')
    const blueprint = parseBlueprint(JSON.stringify(storedBlueprint))
    previewSavedBlueprint.value = {source, blueprint}
  } catch (exception) {
    if (request === previewSavedBlueprintRequest) {
      previewSavedBlueprintError.value = exception.message || '读取模型版本失败。'
    }
  } finally {
    if (request === previewSavedBlueprintRequest) previewSavedBlueprintLoading.value = false
  }
}, {flush: 'sync'})

watch(modelVersions, versions => {
  if (!previewSource.value.startsWith('saved:')) return
  const versionId = previewSource.value.slice('saved:'.length)
  if (!versions.some(version => String(version.id) === versionId)) previewSource.value = 'current'
}, {flush: 'sync'})

watch(modelVersions, versions => {
  if (queryVersionId.value && !versions.some(version => String(version.id) === queryVersionId.value)) {
    queryVersionId.value = ''
  }
}, {flush: 'sync'})

watch(modelVersions, versions => {
  if (savedDependencyVersionId.value && !versions.some(version => String(version.id) === savedDependencyVersionId.value)) {
    savedDependencyVersionId.value = ''
  }
}, {flush: 'sync'})

watch(queryVersionId, async versionId => {
  const request = ++queryVersionRequest
  queryVersionBlueprint.value = null
  queryVersionError.value = ''
  queryVersionLoading.value = false
  queryModel.value = ''
  querySql.value = ''
  if (!versionId) return
  if (!modelVersions.value.some(version => String(version.id) === versionId)) {
    queryVersionError.value = '所选模型版本已不存在，请刷新版本列表后重新选择。'
    return
  }

  queryVersionLoading.value = true
  try {
    const detail = await responseValue(
      await fetch(`/api/demo/v2/model-versions/${encodeURIComponent(versionId)}`),
      '读取模型版本失败',
    )
    if (request !== queryVersionRequest) return
    const storedBlueprint = detail.blueprint || detail.version?.blueprint
    if (!storedBlueprint) throw new Error('模型版本没有可用的蓝图。')
    const blueprint = parseBlueprint(JSON.stringify(storedBlueprint))
    queryVersionBlueprint.value = blueprint
    queryModel.value = blueprint.tables[0]?.name || ''
    querySql.value = queryModel.value ? queryForModel(queryModel.value) : ''
  } catch (exception) {
    if (request === queryVersionRequest) queryVersionError.value = exception.message || '读取模型版本失败。'
  } finally {
    if (request === queryVersionRequest) queryVersionLoading.value = false
  }
}, {flush: 'sync'})

watch(savedDependencyVersionId, versionId => {
  void loadSavedModelDependencyBlueprint(versionId)
}, {flush: 'sync'})

watch(() => [route.query.version, route.query.model, modelVersions.value], ([versionValue, modelValue, versions]) => {
  if (typeof versionValue !== 'string' || !versions.some(version => String(version.id) === versionValue)) return
  const model = typeof modelValue === 'string' ? modelValue : ''
  savedDependencyOpenTarget.value = model ? {versionId: versionValue, model} : null
  if (savedDependencyVersionId.value !== versionValue) {
    savedDependencyVersionId.value = versionValue
    return
  }
  if (model && savedDependencyBlueprint.value && savedDependencyModels.value.includes(model)) {
    savedDependencyOpenTarget.value = null
    savedDependencyModel.value = model
  }
}, {immediate: true})

async function loadSavedModelDependencyBlueprint(versionId) {
  const request = ++savedDependencyBlueprintRequest
  savedDependencyRequest++
  savedDependencyBlueprint.value = null
  savedDependencyDetail.value = null
  savedDependencyBlueprintLoading.value = false
  savedDependencyBlueprintError.value = ''
  savedDependencyLineageError.value = ''
  savedDependencyModel.value = ''
  savedDependencyResult.value = null
  savedDependencyLoading.value = false
  savedDependencyError.value = ''
  if (!versionId) return
  if (!modelVersions.value.some(version => String(version.id) === versionId)) {
    savedDependencyBlueprintError.value = '所选模型版本已不存在，请刷新版本列表后重新选择。'
    return
  }

  savedDependencyBlueprintLoading.value = true
  try {
    const detail = await responseValue(
      await fetch(`/api/demo/v2/model-versions/${encodeURIComponent(versionId)}`),
      '读取模型版本失败',
    )
    if (request !== savedDependencyBlueprintRequest) return
    if (String(detail.version?.id || '') !== String(versionId)) throw new Error('读取到的模型版本与所选版本不一致。')
    const storedBlueprint = detail.blueprint || detail.version?.blueprint
    if (!storedBlueprint) throw new Error('模型版本没有可用的蓝图。')
    const blueprint = parseBlueprint(JSON.stringify(storedBlueprint))
    savedDependencyBlueprint.value = blueprint
    savedDependencyDetail.value = {
      versionId: String(versionId),
      detail: {
        ...detail,
        blueprint,
        lineage: Array.isArray(detail.lineage) ? detail.lineage : [],
        unresolved_lineage: Array.isArray(detail.unresolved_lineage) ? detail.unresolved_lineage : [],
      },
    }
    const openTarget = savedDependencyOpenTarget.value
    const preferredModel = openTarget?.versionId === versionId && savedDependencyModels.value.includes(openTarget.model)
      ? openTarget.model
      : ''
    if (openTarget?.versionId === versionId) savedDependencyOpenTarget.value = null
    if (preferredModel) savedDependencyModel.value = preferredModel
    else if (!savedDependencyModels.value.includes(savedDependencyModel.value)) savedDependencyModel.value = blueprint.tables[0]?.name || ''
  } catch (exception) {
    if (request === savedDependencyBlueprintRequest) {
      savedDependencyBlueprintError.value = exception.message || '读取模型版本失败。'
    }
  } finally {
    if (request === savedDependencyBlueprintRequest) savedDependencyBlueprintLoading.value = false
  }
}

watch([savedDependencyBlueprint, savedDependencyModel], () => {
  void loadSavedModelDependencies()
}, {flush: 'sync'})

watch([savedDependencyVersionId, savedDependencyModel], () => {
  savedDependencyLineageError.value = ''
}, {flush: 'sync'})

watch([savedDependencyVersionId, savedDependencyBlueprint, savedDependencyModel, savedDependencyResult, savedDependencySqlDialect], () => {
  savedDependencySqlRequest++
  savedDependencySql.value = ''
  savedDependencySqlLoading.value = false
  savedDependencySqlError.value = ''
  savedDependencySqlMessage.value = ''
  savedDependencySqlUnavailable.value = false
  savedDependencySqlBlank.value = false
}, {flush: 'sync'})

watch([savedDependencyVersionId, savedDependencyModel], () => {
  void loadSavedModelTestResults()
}, {flush: 'sync'})

watch([queryVersionId, queryModel, querySql, queryLimit], () => {
  queryRequest++
  queryResult.value = null
  queryError.value = ''
  queryLoading.value = false
}, {flush: 'sync'})

watch(modelDependencyModels, models => {
  if (!models.includes(modelDependencyModel.value)) modelDependencyModel.value = models[0] || ''
}, {flush: 'sync'})

watch([blueprintText, modelDependencyModel], () => {
  void loadModelDependencies()
}, {flush: 'sync'})

watch([blueprintText, previewSource, previewSavedBlueprint, previewModel, previewDialect], () => {
  previewRequest++
  previewSql.value = ''
  previewSqlState.value = ''
  previewLoading.value = false
  previewError.value = ''
  previewMessage.value = ''
}, {flush: 'sync'})

function hasModelVersion(id) {
  return id !== '' && id !== null && id !== undefined
}

function unresolvedLineageReason(reason) {
  return ({
    unsupported_expression: '表达式无法解析为确定的字段来源。',
    count_has_no_field_reference: 'COUNT 没有指向具体来源字段。',
    missing_source_table: '蓝图没有提供来源模型。',
    missing_source_column: '蓝图没有提供来源字段。',
    unknown_source_table: '找不到来源模型。',
    ambiguous_source_table: '来源模型名称不唯一。',
    unknown_source_column: '来源模型中找不到该字段。',
    ambiguous_source_column: '来源模型中有多个同名字段。',
    unqualified_source_column: '字段引用没有限定来源模型。',
    invalid_group_by: '聚合分组字段定义无效。',
    unknown_group_by_column: '来源模型中找不到该分组字段。',
  })[reason] || `无法解析来源（${reason}）。`
}

function formatLineageExpression(expression) {
  return typeof expression === 'string' ? expression : JSON.stringify(expression)
}

function versionLabel(version) {
  const created = version.created_at ? String(version.created_at).replace('T', ' ').replace('Z', ' UTC') : '时间未知'
  const tables = Number.isFinite(version.table_count) ? version.table_count : 0
  const fields = Number.isFinite(version.field_count) ? version.field_count : 0
  return `版本 ${version.id} · ${created} · ${tables} 表 / ${fields} 字段`
}

function modelDiffVersionLabel(versionId) {
  const version = modelVersions.value.find(item => String(item.id) === String(versionId))
  return version ? versionLabel(version) : '未选择版本'
}

function downloadFieldContractReport(format) {
  if (!modelDiffResult.value) return
  const reportOptions = {
    rows: modelDiffFieldContracts.value,
    relationships: modelDiffResult.value?.diff?.relationships || [],
    modelName: modelDiffModels.value.join('、') || undefined,
    beforeVersion: {id: modelDiffLeftId.value, label: modelDiffVersionLabel(modelDiffLeftId.value)},
    afterVersion: {id: modelDiffRightId.value, label: modelDiffVersionLabel(modelDiffRightId.value)},
  }
  const isCsv = format === 'csv'
  const content = isCsv ? formatFieldContractCsv(reportOptions) : formatFieldContractMarkdown(reportOptions)
  const extension = isCsv ? 'csv' : 'md'
  const type = isCsv ? 'text/csv;charset=utf-8' : 'text/markdown;charset=utf-8'
  const blobUrl = URL.createObjectURL(new Blob([content], {type}))
  const anchor = document.createElement('a')
  anchor.href = blobUrl
  anchor.download = `v${modelDiffLeftId.value}-to-v${modelDiffRightId.value}-字段契约差异报告.${extension}`.replace(/[\\/:*?"<>|]/g, '_')
  document.body.append(anchor)
  anchor.click()
  anchor.remove()
  window.setTimeout(() => URL.revokeObjectURL(blobUrl), 1000)
}

function diffSqlLines(beforeSql, afterSql) {
  const before = beforeSql.split(/\r?\n/)
  const after = afterSql.split(/\r?\n/)
  let prefixLength = 0
  while (prefixLength < before.length && prefixLength < after.length
    && before[prefixLength] === after[prefixLength]) prefixLength++
  let suffixLength = 0
  while (suffixLength < before.length - prefixLength && suffixLength < after.length - prefixLength
    && before[before.length - suffixLength - 1] === after[after.length - suffixLength - 1]) suffixLength++

  const beforeMiddle = before.slice(prefixLength, before.length - suffixLength)
  const afterMiddle = after.slice(prefixLength, after.length - suffixLength)
  const lines = before.slice(0, prefixLength).map(text => ({type: 'context', text}))
  if (beforeMiddle.length * afterMiddle.length <= 1000000) {
    const lcs = Array.from({length: beforeMiddle.length + 1}, () => new Uint32Array(afterMiddle.length + 1))
    for (let beforeIndex = beforeMiddle.length - 1; beforeIndex >= 0; beforeIndex--) {
      for (let afterIndex = afterMiddle.length - 1; afterIndex >= 0; afterIndex--) {
        lcs[beforeIndex][afterIndex] = beforeMiddle[beforeIndex] === afterMiddle[afterIndex]
          ? lcs[beforeIndex + 1][afterIndex + 1] + 1
          : Math.max(lcs[beforeIndex + 1][afterIndex], lcs[beforeIndex][afterIndex + 1])
      }
    }
    let beforeIndex = 0
    let afterIndex = 0
    while (beforeIndex < beforeMiddle.length && afterIndex < afterMiddle.length) {
      if (beforeMiddle[beforeIndex] === afterMiddle[afterIndex]) {
        lines.push({type: 'context', text: beforeMiddle[beforeIndex]})
        beforeIndex++
        afterIndex++
      } else if (lcs[beforeIndex + 1][afterIndex] >= lcs[beforeIndex][afterIndex + 1]) {
        lines.push({type: 'removed', text: beforeMiddle[beforeIndex++]})
      } else {
        lines.push({type: 'added', text: afterMiddle[afterIndex++]})
      }
    }
    while (beforeIndex < beforeMiddle.length) lines.push({type: 'removed', text: beforeMiddle[beforeIndex++]})
    while (afterIndex < afterMiddle.length) lines.push({type: 'added', text: afterMiddle[afterIndex++]})
  } else {
    lines.push(...beforeMiddle.map(text => ({type: 'removed', text})))
    lines.push(...afterMiddle.map(text => ({type: 'added', text})))
  }
  if (suffixLength) lines.push(...before.slice(before.length - suffixLength).map(text => ({type: 'context', text})))
  return lines
}

function downloadSavedModelDictionary() {
  const table = savedModelDictionaryTable.value
  const fields = savedModelDictionaryFields.value
  const versionId = savedDependencyVersionId.value
  if (!table || !fields.length || !versionId) return
  const escapeCell = value => String(value).replace(/\|/g, '\\|').replace(/\r?\n/g, '<br>')
  const rows = fields.map(field => `| ${escapeCell(field.name)} | ${escapeCell(field.type)} | ${escapeCell(field.description || '暂无字段说明（请补充）')} |`)
  const markdown = [
    `# ${table.name} 字段说明书`,
    '',
    `- 模型版本：${versionId}`,
    `- 模型层级：${table.layer || '未分层'}`,
    `- 来源：${table.source || '—'}`,
    '',
    '| 字段名 | 类型 | 字段说明 |',
    '| --- | --- | --- |',
    ...rows,
    '',
  ].join('\n')
  const blobUrl = URL.createObjectURL(new Blob([markdown], {type: 'text/markdown;charset=utf-8'}))
  const anchor = document.createElement('a')
  anchor.href = blobUrl
  anchor.download = `${table.name}-v${versionId}-字段说明书.md`.replace(/[\\/:*?"<>|]/g, '_')
  document.body.append(anchor)
  anchor.click()
  anchor.remove()
  window.setTimeout(() => URL.revokeObjectURL(blobUrl), 1000)
}

function changeLabel(change) {
  return {added: '新增', removed: '删除', modified: '修改'}[change] || change || '未知'
}

function diffChangeLabel(section, change) {
  const label = changeLabel(change)
  return section === 'relationships' ? `${label}关系` : label
}

function formatDiffValue(value) {
  if (value === undefined || value === null) return '—'
  if (typeof value === 'string') return value
  try { return JSON.stringify(value, null, 2) } catch { return String(value) }
}

function diffIdentity(item) {
  const identity = item?.identity ?? item
  if (typeof identity === 'string') return identity
  if (identity && typeof identity === 'object') {
    if (identity.table && identity.name) return `${identity.table}.${identity.name}`
    if (identity.name) return String(identity.name)
    const source = identity.source || identity.source_table
    const target = identity.target || identity.target_table
    if (source || target) {
      const sourceColumns = identity.source_columns || identity.columns?.source || []
      const targetColumns = identity.target_columns || identity.columns?.target || []
      const side = columns => Array.isArray(columns) ? `(${columns.join(', ')})` : columns ? `(${columns})` : ''
      return `${source || '未知来源'}${side(sourceColumns)} → ${target || '未知目标'}${side(targetColumns)}`
    }
    return formatDiffValue(identity).replace(/\s+/g, ' ')
  }
  if (item?.table && item?.name) return `${item.table}.${item.name}`
  if (item?.name) return String(item.name)
  return '未命名项'
}

function diffItemKey(section, item) {
  return `${section}:${item.change}:${diffIdentity(item)}`
}

function diffItemId(section, index) {
  return `model-diff-${section}-${index}`
}

function modelDiffImpactChange(item) {
  if (!item || typeof item.table !== 'string' || typeof item.name !== 'string') return null
  if (item.change === 'added') return {change: 'added', versionSide: 'after'}
  if (item.change === 'removed') return {change: 'removed', versionSide: 'before'}
  if (item.change === 'modified' && item.changed_properties?.includes('type')
    && typeof item.after?.type === 'string' && item.after.type.trim()) {
    return {change: 'type_incompatible', newType: item.after.type, versionSide: 'before'}
  }
  return null
}

function modelDiffImpactKey(item) {
  return JSON.stringify([item.table, item.name])
}

function modelDiffImpactState(item) {
  return modelDiffImpactStates.value[modelDiffImpactKey(item)] || {}
}

function clearModelDiffImpactPreviews() {
  modelDiffImpactGeneration++
  modelDiffImpactStates.value = {}
  modelDiffImpactRequests.clear()
}

async function loadModelDiffImpact(item) {
  const change = modelDiffImpactChange(item)
  if (!change || modelDiffLoading.value) return
  const versionId = change.versionSide === 'after' ? modelDiffRightId.value : modelDiffLeftId.value
  if (!hasModelVersion(versionId)) return
  const key = modelDiffImpactKey(item)
  const generation = modelDiffImpactGeneration
  const request = (modelDiffImpactRequests.get(key) || 0) + 1
  modelDiffImpactRequests.set(key, request)
  modelDiffImpactStates.value[key] = {loading: true, error: '', result: null}
  const body = {
    version_id: versionId,
    table: item.table,
    field: item.name,
    change: change.change,
  }
  if (change.change === 'type_incompatible') body.new_type = change.newType
  try {
    const result = await responseValue(await fetch('/api/demo/v2/column-impact', {
      method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body),
    }), '预览字段下游影响失败')
    if (generation === modelDiffImpactGeneration && request === modelDiffImpactRequests.get(key)) {
      modelDiffImpactStates.value[key] = {loading: false, error: '', result}
    }
  } catch (exception) {
    if (generation === modelDiffImpactGeneration && request === modelDiffImpactRequests.get(key)) {
      modelDiffImpactStates.value[key] = {loading: false, error: exception.message || '预览字段下游影响失败。', result: null}
    }
  }
}

function locateDiffItem(section, index) {
  const target = document.getElementById(diffItemId(section, index))
  if (!target) return
  target.focus({preventScroll: true})
  target.scrollIntoView({block: 'center'})
}

function upsertModelVersion(version) {
  if (!version || !hasModelVersion(version.id)) return
  const existing = modelVersions.value.findIndex(item => String(item.id) === String(version.id))
  if (existing >= 0) {
    modelVersions.value.splice(existing, 1, {...modelVersions.value[existing], ...version})
  } else {
    modelVersions.value.unshift(version)
  }
}

async function responseValue(response, fallback) {
  const value = await response.json().catch(() => null)
  if (!response.ok) throw new Error(value?.detail || `${fallback}（HTTP ${response.status}）`)
  if (!value || typeof value !== 'object') throw new Error('服务器返回了无法使用的数据')
  return value
}

async function loadModelVersions() {
  const request = ++modelVersionsRequest
  modelVersionsLoading.value = true
  modelVersionsError.value = ''
  try {
    const value = await responseValue(await fetch('/api/demo/v2/model-versions'), '加载模型版本失败')
    if (request !== modelVersionsRequest) return
    const versions = Array.isArray(value.versions) ? value.versions.filter(version => hasModelVersion(version?.id)) : []
    modelVersions.value = versions
    if (!versions.some(version => String(version.id) === String(modelDiffLeftId.value))) modelDiffLeftId.value = ''
    if (!versions.some(version => String(version.id) === String(modelDiffRightId.value))) modelDiffRightId.value = ''
  } catch (exc) {
    if (request === modelVersionsRequest) modelVersionsError.value = exc.message
  } finally {
    if (request === modelVersionsRequest) modelVersionsLoading.value = false
  }
}

function clearColumnImpactResult() {
  columnImpactRequest++
  columnImpactResult.value = null
  columnImpactError.value = ''
  columnImpactLoading.value = false
}

watch(columnImpactVersionId, async versionId => {
  const request = ++columnImpactBlueprintRequest
  clearColumnImpactResult()
  columnImpactBlueprint.value = null
  columnImpactTable.value = ''
  columnImpactField.value = ''
  columnImpactBlueprintError.value = ''
  if (!hasModelVersion(versionId)) {
    columnImpactBlueprintLoading.value = false
    return
  }
  columnImpactBlueprintLoading.value = true
  try {
    const detail = await responseValue(await fetch(`/api/demo/v2/model-versions/${encodeURIComponent(versionId)}`), '读取模型版本失败')
    if (request !== columnImpactBlueprintRequest) return
    const blueprint = detail.blueprint || detail.version?.blueprint
    if (!blueprint || !Array.isArray(blueprint.tables)) throw new Error('模型版本没有可用的字段蓝图。')
    columnImpactBlueprint.value = blueprint
    columnImpactTable.value = blueprint.tables.find(table => typeof table?.name === 'string')?.name || ''
    const firstTable = blueprint.tables.find(table => table?.name === columnImpactTable.value)
    const firstColumn = Array.isArray(firstTable?.columns) ? firstTable.columns[0] : null
    columnImpactField.value = typeof firstColumn === 'string' ? firstColumn : firstColumn?.name || ''
  } catch (exception) {
    if (request === columnImpactBlueprintRequest) columnImpactBlueprintError.value = exception.message || '读取模型版本失败。'
  } finally {
    if (request === columnImpactBlueprintRequest) columnImpactBlueprintLoading.value = false
  }
}, {flush: 'sync'})

watch(columnImpactTable, tableName => {
  const table = columnImpactTables.value.find(item => item.name === tableName)
  const columns = Array.isArray(table?.columns) ? table.columns : []
  const fields = columns.map(column => typeof column === 'string' ? column : column?.name)
    .filter(field => typeof field === 'string' && field)
  if (!fields.includes(columnImpactField.value)) columnImpactField.value = fields[0] || ''
})

watch([columnImpactVersionId, columnImpactTable, columnImpactField, columnImpactChange, columnImpactNewName, columnImpactNewType], clearColumnImpactResult)

function columnImpactStatusLabel(status) {
  return ({
    missing_field: '找不到字段',
    no_impact: '没有下游影响',
    impacts: '发现下游影响',
    cycle: '发现循环依赖',
  })[status] || '字段影响分析结果'
}

function columnImpactChangeLabel(change) {
  return ({removed: '删除字段', renamed: '重命名字段', type_incompatible: '修改字段类型'})[change] || change || '未知变更'
}

async function loadColumnImpact() {
  if (!columnImpactCanRun.value || columnImpactLoading.value) return
  const request = ++columnImpactRequest
  columnImpactLoading.value = true
  columnImpactError.value = ''
  columnImpactResult.value = null
  const body = {
    version_id: columnImpactVersionId.value,
    table: columnImpactTable.value,
    field: columnImpactField.value,
    change: columnImpactChange.value,
  }
  if (columnImpactChange.value === 'renamed') body.new_name = columnImpactNewName.value
  if (columnImpactChange.value === 'type_incompatible') body.new_type = columnImpactNewType.value
  try {
    const result = await responseValue(await fetch('/api/demo/v2/column-impact', {
      method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body),
    }), '查询字段变更影响失败')
    if (request === columnImpactRequest) columnImpactResult.value = result
  } catch (exception) {
    if (request === columnImpactRequest) columnImpactError.value = exception.message || '查询字段变更影响失败。'
  } finally {
    if (request === columnImpactRequest) columnImpactLoading.value = false
  }
}

async function loadModelDiff() {
  modelDiffError.value = ''
  if (!canCompareModels.value) {
    if (modelDiffSameVersion.value) modelDiffError.value = '请选择两个不同的模型版本。'
    return
  }
  clearModelDiffImpactPreviews()
  const request = ++modelDiffRequest
  modelDiffLoading.value = true
  try {
    const value = await responseValue(await fetch('/api/demo/v2/model-diff', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({left_id: modelDiffLeftId.value, right_id: modelDiffRightId.value}),
    }), '比较模型版本失败')
    if (request === modelDiffRequest) modelDiffResult.value = value
  } catch (exc) {
    if (request === modelDiffRequest) {
      modelDiffResult.value = null
      modelDiffError.value = exc.message
    }
  } finally {
    if (request === modelDiffRequest) modelDiffLoading.value = false
  }
}

function stableModelDiffJson(value) {
  if (Array.isArray(value)) return `[${value.map(stableModelDiffJson).join(',')}]`
  if (value && typeof value === 'object') {
    return `{${Object.keys(value).sort().map(key => `${JSON.stringify(key)}:${stableModelDiffJson(value[key])}`).join(',')}}`
  }
  const serialized = JSON.stringify(value)
  return serialized === undefined ? 'undefined' : serialized
}

function normalizeModelDiffBlueprint(blueprint) {
  const normalized = JSON.parse(JSON.stringify(blueprint))
  if (Array.isArray(normalized.tables)) {
    normalized.tables = normalized.tables.map(table => {
      if (!table || typeof table !== 'object') return table
      const normalizedTable = {...table}
      if (Array.isArray(normalizedTable.columns)) {
        normalizedTable.columns = normalizedTable.columns.slice().sort((left, right) => {
          const leftName = typeof left === 'string' ? left : left?.name || ''
          const rightName = typeof right === 'string' ? right : right?.name || ''
          return leftName < rightName ? -1 : leftName > rightName ? 1 : stableModelDiffJson(left).localeCompare(stableModelDiffJson(right))
        })
      }
      return normalizedTable
    }).sort((left, right) => {
      const leftName = left?.name || ''
      const rightName = right?.name || ''
      return leftName < rightName ? -1 : leftName > rightName ? 1 : stableModelDiffJson(left).localeCompare(stableModelDiffJson(right))
    })
  }
  if (Array.isArray(normalized.relationships)) {
    normalized.relationships = normalized.relationships.slice().sort((left, right) =>
      stableModelDiffJson(left).localeCompare(stableModelDiffJson(right)))
  }
  return normalized
}

async function previewVersionModelSql(blueprint, modelName, dialect) {
  if (!blueprint.tables.some(table => table?.name === modelName)) return {status: 'missing-model'}
  try {
    const result = await studioRequest('preview', {
      blueprint: normalizeModelDiffBlueprint(blueprint), model_name: modelName, dialect,
    })
    const sql = typeof result.sql === 'string' ? result.sql : result.sql?.[modelName]
    if (typeof sql !== 'string') return {status: 'missing-sql'}
    if (!sql.trim()) return {status: 'blank'}
    return {status: 'ok', sql}
  } catch (exception) {
    return {status: 'error', error: exception.message || '生成 SQL 预览失败。'}
  }
}

async function loadModelSqlDiff() {
  if (!modelDiffSqlCanRun.value || modelDiffSqlLoading.value) return
  const request = ++modelDiffSqlRequest
  const leftBlueprint = modelDiffLeftBlueprint.value
  const rightBlueprint = modelDiffRightBlueprint.value
  const modelName = modelDiffModelName.value
  const dialectValue = modelDiffDialect.value
  modelDiffSqlLoading.value = true
  modelDiffSqlResult.value = null
  modelDiffSqlError.value = ''
  try {
    const [before, after] = await Promise.all([
      previewVersionModelSql(leftBlueprint, modelName, dialectValue),
      previewVersionModelSql(rightBlueprint, modelName, dialectValue),
    ])
    if (request === modelDiffSqlRequest) modelDiffSqlResult.value = {before, after}
  } catch (exception) {
    if (request === modelDiffSqlRequest) modelDiffSqlError.value = exception.message || '比较 SQL 失败。'
  } finally {
    if (request === modelDiffSqlRequest) modelDiffSqlLoading.value = false
  }
}

function resetImport() {
  importVersion++
  exampleVersion++
  lineageLoading.value = false
  lineageError.value = ''
  files.value = []
  profile.value = null
  payload.value = null
  compiled.value = null
  compiledModel.value = null
  compiledBlueprint.value = ''
  savedLineage.value = null
  blueprintText.value = ''
  originalBlueprint.value = ''
  selectedTable.value = ''
  if (!exampleLineage.value) selectedField.value = ''
  lineageNavigationRequest++
  lineageNavigationLoading.value = false
  lineageNavigationError.value = ''
  loading.value = ''
  error.value = ''
  compileError.value = ''
  joinError.value = ''
}

function selectFiles(list) {
  resetImport()
  files.value = [...list]
}

async function profileInput() {
  if (loading.value || joinBusy.value || !files.value.length) return
  const version = ++importVersion
  error.value = ''
  loading.value = 'profile'
  try {
    const upload = await importPayload(files.value, mode.value)
    if (version !== importVersion) return
    const result = await studioRequest('profile', upload)
    if (version !== importVersion) return
    const text = JSON.stringify(result.blueprint, null, 2)
    parseBlueprint(text)
    payload.value = upload
    profile.value = result.profile
    originalBlueprint.value = text
    blueprintText.value = text
    selectedTable.value = result.profile.tables[0]?.name ?? ''
  } catch (exc) {
    if (version === importVersion) error.value = exc.message
  } finally {
    if (version === importVersion) loading.value = ''
  }
}

async function openJoinWorkbench() {
  const tables = Object.entries(payload.value?.tables || {})
  if (!tables.length || joinBusy.value) return
  joinBusy.value = true
  joinError.value = ''
  try {
    const uploaded = await Promise.all(tables.map(async ([name, csv_text]) => {
      const response = await fetch('/api/demo/join/datasets', {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({name, csv_text}),
      })
      const result = await response.json().catch(() => null)
      if (!response.ok) throw new Error(result?.detail || `导入 ${name} 失败（HTTP ${response.status}）`)
      return result.dataset
    }))
    const query = {left_id: uploaded[0]?.id}
    if (uploaded[1]?.id) query.right_id = uploaded[1].id
    await router.push({
      path: '/join-datasets',
      query,
    })
  } catch (exception) {
    joinError.value = exception.message || '导入关联数据表失败。'
  } finally {
    joinBusy.value = false
  }
}

watch(() => route.query.dataset_id, async datasetId => {
  const version = ++handoffVersion
  if (typeof datasetId !== 'string' || !datasetId) return
  resetImport()
  try {
    const response = await fetch(`/api/demo/join/datasets/${encodeURIComponent(datasetId)}`)
    const result = await response.json().catch(() => null)
    if (!response.ok) throw new Error(result?.detail || `Could not load saved dataset (HTTP ${response.status})`)
    if (version !== handoffVersion || typeof result?.csv_text !== 'string') return
    const name = String(result.dataset?.name || 'joined_dataset').replace(/[^A-Za-z0-9_]/g, '_')
    files.value = [new File([result.csv_text], `${name}.csv`, {type: 'text/csv'})]
    mode.value = 'csv'
    await profileInput()
  } catch (exception) {
    if (version === handoffVersion) error.value = exception.message
  }
}, {immediate: true})

watch([modelDiffLeftId, modelDiffRightId], () => {
  modelDiffRequest++
  modelDiffLoading.value = false
  modelDiffResult.value = null
  modelDiffError.value = ''
  modelDiffSqlRequest++
  modelDiffSqlLoading.value = false
  modelDiffSqlResult.value = null
  modelDiffSqlError.value = ''
  clearModelDiffImpactPreviews()
}, {flush: 'sync'})

onMounted(loadModelVersions)

async function compileInput() {
  if (!payload.value || loading.value) return
  const version = importVersion
  const text = blueprintText.value
  compileError.value = ''
  loading.value = 'compile'
  try {
    const blueprint = parseBlueprint(text)
    const result = await studioRequest('compile', {...payload.value, blueprint})
    if (version !== importVersion) return
    compiled.value = result
    compiledModel.value = blueprint
    compiledBlueprint.value = text
    if (result.model_version) upsertModelVersion(result.model_version)
    showImportLineage()
  } catch (exc) {
    if (version === importVersion) compileError.value = exc.message
  } finally {
    if (version === importVersion) loading.value = ''
  }
}

async function previewInput() {
  if (previewLoading.value) return
  const blueprint = previewBlueprint.value
  if (!blueprint) {
    previewError.value = previewSourceError.value || previewBlueprintError.value || '所选蓝图当前不可用。'
    return
  }
  if (!previewModels.value.includes(previewModel.value)) {
    previewError.value = '所选蓝图中没有此模型。'
    return
  }
  const request = ++previewRequest
  previewLoading.value = true
  previewError.value = ''
  previewMessage.value = ''
  previewSqlState.value = ''
  try {
    const result = await studioRequest('preview', {
      blueprint,
      model_name: previewModel.value,
      dialect: previewDialect.value,
    })
    if (request !== previewRequest) return
    const sql = typeof result.sql === 'string' ? result.sql : result.sql?.[previewModel.value]
    if (typeof sql !== 'string') {
      previewSqlState.value = 'missing'
      return
    }
    if (!sql.trim()) {
      previewSqlState.value = 'blank'
      return
    }
    previewSql.value = sql
  } catch (exception) {
    if (request === previewRequest) {
      previewError.value = `模型「${previewModel.value}」的 SQL 预览失败：${exception.message || '生成 SQL 预览失败。'}`
    }
  } finally {
    if (request === previewRequest) previewLoading.value = false
  }
}

function queryForModel(modelName) {
  const quotedName = modelName.replace(/"/g, '""')
  return `SELECT * FROM "${quotedName}"`
}

function updateQueryModelSql() {
  if (queryModel.value) querySql.value = queryForModel(queryModel.value)
}

function resetQuerySql() {
  updateQueryModelSql()
}

function queryCellValue(value) {
  if (value === null || value === undefined) return 'NULL'
  if (typeof value === 'object') {
    try { return JSON.stringify(value) } catch { return String(value) }
  }
  return String(value)
}

async function runQueryPreview() {
  if (queryLoading.value || !queryVersionId.value || !queryModel.value || !querySql.value.trim()) return
  const request = ++queryRequest
  queryLoading.value = true
  queryError.value = ''
  queryResult.value = null
  try {
    const result = await studioRequest('query-preview', {
      version_id: queryVersionId.value,
      sql: querySql.value,
      limit: queryLimit.value,
    })
    if (request !== queryRequest) return
    if (!Array.isArray(result.columns) || !result.columns.every(column => typeof column === 'string')
      || !Array.isArray(result.rows) || result.rows.some(row => !Array.isArray(row))) {
      throw new Error('服务器返回的查询结果格式无效。')
    }
    const rowCount = result.rows.length
    queryResult.value = {
      columns: result.columns,
      rows: result.rows,
      total_count: Number.isFinite(result.total_count) ? result.total_count : rowCount,
      returned_count: Number.isFinite(result.returned_count) ? result.returned_count : rowCount,
      truncated: result.truncated === true,
    }
  } catch (exception) {
    if (request === queryRequest) queryError.value = exception.message || '查询已保存模型失败。'
  } finally {
    if (request === queryRequest) queryLoading.value = false
  }
}

async function openSavedModelDependency() {
  if (!queryVersionId.value || !queryModels.value.includes(queryModel.value)) return
  const sameVersion = savedDependencyVersionId.value === queryVersionId.value
  if (sameVersion && savedDependencyBlueprint.value) {
    savedDependencyOpenTarget.value = null
    savedDependencyModel.value = queryModel.value
  } else {
    savedDependencyOpenTarget.value = {versionId: queryVersionId.value, model: queryModel.value}
    if (sameVersion) {
      if (!savedDependencyBlueprintLoading.value) {
        void loadSavedModelDependencyBlueprint(queryVersionId.value)
      }
    } else {
      savedDependencyVersionId.value = queryVersionId.value
    }
  }
  await nextTick()
  savedModelDependenciesPanel.value?.scrollIntoView({behavior: 'smooth', block: 'start'})
}

async function loadSavedModelDependencies() {
  const request = ++savedDependencyRequest
  const table = savedDependencyModel.value
  const blueprint = savedDependencyBlueprint.value
  savedDependencyResult.value = null
  savedDependencyError.value = ''
  if (!savedDependencyVersionId.value || !blueprint || !table || !savedDependencyModels.value.includes(table)) {
    savedDependencyLoading.value = false
    return
  }

  savedDependencyLoading.value = true
  try {
    const result = await responseValue(await fetch('/api/demo/v2/model-dependencies', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({blueprint, table}),
    }), '查询模型依赖失败')
    if (request !== savedDependencyRequest) return
    savedDependencyResult.value = result
  } catch (exception) {
    if (request === savedDependencyRequest) savedDependencyError.value = exception.message || '查询模型依赖失败。'
  } finally {
    if (request === savedDependencyRequest) savedDependencyLoading.value = false
  }
}

async function previewSavedModelSql() {
  if (savedDependencySqlLoading.value) return
  const blueprint = savedDependencyBlueprint.value
  const modelName = savedDependencyResult.value?.table?.name
  const dialect = savedDependencySqlDialect.value
  if (!blueprint || !modelName || !savedDependencyModels.value.includes(modelName)) {
    savedDependencySqlError.value = '所选模型蓝图当前不可用。'
    return
  }

  const request = ++savedDependencySqlRequest
  savedDependencySqlLoading.value = true
  savedDependencySqlError.value = ''
  savedDependencySqlMessage.value = ''
  savedDependencySqlUnavailable.value = false
  savedDependencySqlBlank.value = false
  savedDependencySql.value = ''
  try {
    const result = await studioRequest('preview', {blueprint, model_name: modelName, dialect})
    if (request !== savedDependencySqlRequest) return
    const sql = typeof result.sql === 'string' ? result.sql : result.sql?.[modelName]
    if (typeof sql !== 'string') {
      savedDependencySqlUnavailable.value = true
      return
    }
    if (!sql.trim()) {
      savedDependencySqlBlank.value = true
      return
    }
    savedDependencySql.value = sql
  } catch (exception) {
    if (request === savedDependencySqlRequest) {
      savedDependencySqlError.value = `模型「${modelName}」的 SQL 预览失败：${exception.message || '生成 SQL 预览失败。'}`
    }
  } finally {
    if (request === savedDependencySqlRequest) savedDependencySqlLoading.value = false
  }
}

async function copySavedModelSql() {
  if (!savedDependencySql.value) return
  try {
    await navigator.clipboard.writeText(savedDependencySql.value)
    savedDependencySqlMessage.value = 'SQL 已复制。'
    savedDependencySqlError.value = ''
  } catch {
    savedDependencySqlError.value = '复制失败，请手动选择并复制 SQL。'
  }
}

function downloadSavedModelSql() {
  const sql = savedDependencySql.value
  const modelName = savedDependencyResult.value?.table?.name
  if (!sql || !modelName) return
  const safeModelName = modelName.replace(/[^A-Za-z0-9_-]/g, '_') || 'model'
  const safeVersionId = String(savedDependencyVersionId.value).replace(/[^A-Za-z0-9_-]/g, '_')
  const url = URL.createObjectURL(new Blob([sql], {type: 'text/sql;charset=utf-8'}))
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = `${safeModelName}-v${safeVersionId}-${savedDependencySqlDialect.value}.sql`
  document.body.append(anchor)
  anchor.click()
  anchor.remove()
  window.setTimeout(() => URL.revokeObjectURL(url), 1000)
}

async function loadSavedModelTestResults() {
  const request = ++savedDependencyTestResultsRequest
  const versionId = savedDependencyVersionId.value
  const model = savedDependencyModel.value
  savedDependencyTestResult.value = null
  savedDependencyTestResultsError.value = ''
  if (!versionId || !model || !savedDependencyModels.value.includes(model)) {
    savedDependencyTestResultsLoading.value = false
    return
  }

  savedDependencyTestResultsLoading.value = true
  try {
    const result = await responseValue(
      await fetch(`/api/demo/v2/model-versions/${encodeURIComponent(versionId)}/models/${encodeURIComponent(model)}/test-results`),
      '读取模型测试结果失败',
    )
    if (request !== savedDependencyTestResultsRequest) return
    if (!Array.isArray(result.test_results)) throw new Error('服务器返回的测试结果格式无效。')
    savedDependencyTestResult.value = result
  } catch (exception) {
    if (request === savedDependencyTestResultsRequest) {
      savedDependencyTestResultsError.value = exception.message || '读取模型测试结果失败。'
    }
  } finally {
    if (request === savedDependencyTestResultsRequest) savedDependencyTestResultsLoading.value = false
  }
}

function selectSavedModelDependency(table) {
  if (!savedDependencyModels.value.includes(table)) return
  savedDependencyLineageError.value = ''
  if (table === savedDependencyModel.value) {
    void loadSavedModelDependencies()
    return
  }
  savedDependencyModel.value = table
}

async function loadModelDependencies() {
  const request = ++modelDependencyRequest
  const table = modelDependencyModel.value
  modelDependencyResult.value = null
  modelDependencyError.value = ''
  if (!table) {
    modelDependencyLoading.value = false
    if (blueprintText.value.trim()) {
      try {
        parseBlueprint(blueprintText.value)
      } catch (exception) {
        modelDependencyError.value = exception.message || '无法读取当前模型蓝图。'
      }
    }
    return
  }
  modelDependencyLoading.value = true
  try {
    const blueprint = parseBlueprint(blueprintText.value)
    const result = await responseValue(await fetch('/api/demo/v2/model-dependencies', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({blueprint, table}),
    }), '查询模型依赖失败')
    if (request !== modelDependencyRequest) return
    modelDependencyResult.value = result
  } catch (exception) {
    if (request === modelDependencyRequest) modelDependencyError.value = exception.message || '查询模型依赖失败。'
  } finally {
    if (request === modelDependencyRequest) modelDependencyLoading.value = false
  }
}

function selectModelDependency(table) {
  if (table === modelDependencyModel.value) {
    void loadModelDependencies()
    return
  }
  modelDependencyModel.value = table
}

async function copyPreviewSql() {
  if (!previewSql.value) return
  try {
    await navigator.clipboard.writeText(previewSql.value)
    previewMessage.value = 'SQL 已复制。'
  } catch {
    previewError.value = '复制失败，请手动选择并复制 SQL。'
  }
}

function downloadPreviewSql() {
  if (!previewSql.value) return
  const safeModelName = previewModel.value.replace(/[^A-Za-z0-9_-]/g, '_') || 'model'
  const url = URL.createObjectURL(new Blob([previewSql.value], {type: 'text/sql;charset=utf-8'}))
  const link = document.createElement('a')
  link.href = url
  link.download = `${safeModelName}-${previewDialect.value}.sql`
  link.click()
  URL.revokeObjectURL(url)
}

function showImportLineage() {
  exampleVersion++
  exampleLineage.value = null
  savedLineage.value = null
  lineageLoading.value = false
  selectedField.value = ''
  lineageError.value = ''
  lineageNavigationRequest++
  lineageNavigationLoading.value = false
  lineageNavigationError.value = ''
}

function selectLineageField(field) {
  lineageNavigationRequest++
  lineageNavigationLoading.value = false
  lineageNavigationError.value = ''
  selectedField.value = field
}

async function copyLineagePath(fields, direction) {
  const request = ++lineageCopyRequest
  const copiedField = selectedField.value
  const copiedEdges = lineageEdges.value
  lineageCopyMessage.value = ''
  lineageCopyError.value = ''
  try {
    await navigator.clipboard.writeText(fields.join(' → '))
    if (request !== lineageCopyRequest || selectedField.value !== copiedField || lineageEdges.value !== copiedEdges) return
    lineageCopyMessage.value = `${direction === 'upstream' ? '上游' : '下游'}路径已复制。`
  } catch {
    if (request !== lineageCopyRequest || selectedField.value !== copiedField || lineageEdges.value !== copiedEdges) return
    lineageCopyError.value = '复制失败，请手动选择并复制路径。'
  }
}

function clearLineageSelection() {
  selectLineageField('')
}

async function openSavedModelFieldLineage(fieldName) {
  savedDependencyLineageError.value = ''
  const modelName = savedDependencyModel.value
  const versionId = String(savedDependencyVersionId.value)
  const savedDetail = savedDependencyDetail.value
  const model = savedModelDictionaryTable.value
  const fieldExists = savedModelDictionaryFields.value.some(field => field.name === fieldName)
  if (!versionId || !modelName || !savedDependencyModels.value.includes(modelName)
    || !savedDetail || savedDetail.versionId !== versionId || !model || !fieldExists) {
    savedDependencyLineageError.value = '所选保存版本、模型或字段已变化，请刷新后重试。'
    return
  }

  lineageNavigationRequest++
  lineageNavigationLoading.value = false
  lineageNavigationError.value = ''
  exampleLineage.value = null
  savedLineage.value = savedDetail.detail
  selectedField.value = `${modelName}.${fieldName}`
  await nextTick()
  lineagePanel.value?.scrollIntoView({behavior: 'smooth', block: 'start'})
}

async function selectLineageSource(field) {
  const request = ++lineageNavigationRequest
  lineageNavigationError.value = ''
  const fieldIsInCurrentGraph = lineageEdges.value.some(edge => edge.source === field || edge.target === field)
  if (fieldIsInCurrentGraph) {
    lineageNavigationLoading.value = false
    selectedField.value = field
    await nextTick()
    if (request === lineageNavigationRequest) lineageGraph.value?.scrollIntoView({behavior: 'smooth', block: 'center'})
    return
  }

  lineageNavigationLoading.value = true
  try {
    const versionList = await responseValue(await fetch('/api/demo/v2/model-versions'), '加载模型版本失败')
    if (request !== lineageNavigationRequest) return
    const versions = Array.isArray(versionList.versions)
      ? versionList.versions.filter(version => hasModelVersion(version?.id))
      : []
    modelVersions.value = versions
    const details = await Promise.all(versions.map(async version => responseValue(
      await fetch(`/api/demo/v2/model-versions/${encodeURIComponent(version.id)}`),
      '读取模型版本失败',
    )))
    if (request !== lineageNavigationRequest) return
    const match = findUniqueSavedLineageMatch(field, details)
    if (!match) throw new Error('没有找到包含此来源字段的唯一且完整的已保存版本。')
    savedLineage.value = match
    exampleLineage.value = null
    selectedField.value = field
    await nextTick()
    if (request === lineageNavigationRequest) lineageGraph.value?.scrollIntoView({behavior: 'smooth', block: 'center'})
  } catch (exception) {
    if (request === lineageNavigationRequest) lineageNavigationError.value = exception.message || '无法打开此来源字段。'
  } finally {
    if (request === lineageNavigationRequest) lineageNavigationLoading.value = false
  }
}

async function loadExample() {
  const version = ++exampleVersion
  lineageNavigationRequest++
  lineageNavigationLoading.value = false
  lineageNavigationError.value = ''
  lineageLoading.value = true
  lineageError.value = ''
  try {
    const result = await studioRequest('lineage')
    if (version !== exampleVersion) return
    exampleLineage.value = result.lineage
    savedLineage.value = null
    selectedField.value = exampleLineage.value.find(edge => edge.target.startsWith('ads_'))?.target || ''
  } catch (exc) {
    if (version === exampleVersion) lineageError.value = exc.message
  } finally {
    if (version === exampleVersion) lineageLoading.value = false
  }
}

const batches = ref([{at: '', csv: ''}, {at: '', csv: ''}])
const scdKey = ref('')
const asOf = ref('')
const scdResult = ref(null)
const scdBusy = ref(false)
const scdError = ref('')
const queriedAt = ref('')
const batchLoading = ref([false, false])
const batchVersions = [0, 0]

function loadScdExample() {
  for (let i = 0; i < batchVersions.length; i++) {
    batchVersions[i]++
    batchLoading.value[i] = false
  }
  scdKey.value = 'tenant_id'
  asOf.value = '2025-06-01T00:00:00Z'
  batches.value = [
    {at: '2025-01-01T00:00:00Z', csv: 'tenant_id,service_level\nt001,starter\nt002,standard\n'},
    {at: '2025-07-01T00:00:00Z', csv: 'tenant_id,service_level\nt001,premium\nt002,standard\n'},
  ]
  scdError.value = ''
}

async function loadBatch(file, index) {
  if (!file) return
  const version = ++batchVersions[index]
  batchLoading.value[index] = true
  scdError.value = ''
  try {
    if (file.size > MAX_UPLOAD_BYTES) throw new Error('单个批次文件不能超过 10 MiB')
    const csv = new TextDecoder('utf-8', {fatal: true}).decode(await file.arrayBuffer())
    if (version === batchVersions[index]) batches.value[index].csv = csv
  } catch (exc) {
    if (version === batchVersions[index]) scdError.value = exc.message
  } finally {
    if (version === batchVersions[index]) batchLoading.value[index] = false
  }
}

async function loadSnapshot() {
  if (scdBusy.value || batchLoading.value.some(Boolean)) return
  scdBusy.value = true
  scdError.value = ''
  const query = {key: scdKey.value, as_of: asOf.value, batches: batches.value.map(batch => ({...batch}))}
  try {
    scdResult.value = await studioRequest('scd2', query)
    queriedAt.value = query.as_of
  } catch (exc) {
    scdError.value = exc.message
  } finally {
    scdBusy.value = false
  }
}
</script>

<style scoped>
.studio { max-width: 1240px; margin: 40px auto; padding: 0 24px 72px; }
.eyebrow { font-size: 12px; letter-spacing: .18em; color: var(--color-accent, #087f8c); }
h1 { font-size: clamp(30px, 4vw, 46px); letter-spacing: -.03em; margin: 14px 0; }
h2 { font-size: 22px; margin: 0 0 16px; }
h3 { font-size: 16px; margin: 16px 0 8px; }
p { color: var(--color-text-secondary, #546374); line-height: 1.65; }
.panel { border: 1px solid #8596a0; border-radius: 14px; padding: 22px; margin: 24px 0; }
.controls { display: flex; align-items: end; flex-wrap: wrap; gap: 16px; margin: 16px 0; }
label { display: grid; gap: 6px; }
input, select, textarea { padding: 9px; border: 1px solid #8596a0; border-radius: 8px; color: inherit; background: var(--color-bg-elevated, #f7fafb); max-width: 100%; }
input[type=file] { max-width: min(310px, 100%); }
textarea { width: 100%; resize: vertical; font-family: monospace; }
button { padding: 10px 15px; border: 1px solid transparent; border-radius: 8px; background: var(--color-accent, #087f8c); color: white; cursor: pointer; }
button:disabled { opacity: .5; cursor: default; }
button.subtle { border-color: #8596a0; background: transparent; color: var(--color-text, #283848); }
.error { color: var(--color-danger, #c43223); }
.note { font-size: 13px; }
.table-wrap { overflow: auto; }
table { width: 100%; border-collapse: collapse; font-size: 13px; }
th, td { text-align: left; padding: 9px 12px; border-bottom: 1px solid #8596a0; white-space: nowrap; }
.relationships, .impact ul { padding-left: 22px; }
.lineage-paths { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 340px), 1fr)); gap: 16px; margin: 16px 0; }
.lineage-paths h4 { margin: 0 0 8px; }
.lineage-paths ol { padding-left: 22px; }
.lineage-paths li { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; margin: 8px 0; }
.lineage-path-text { overflow-wrap: anywhere; }
.column-impact-query { padding: 14px; margin: 20px 0; border: 1px solid #8596a0; border-radius: 10px; }
.column-impact-query h3 { margin-top: 0; }
.column-impact-result > h3 { margin-top: 0; }
.impact-model-group { padding: 8px 12px; margin: 12px 0; border-left: 3px solid var(--color-accent, #087f8c); background: var(--color-bg-elevated, #f7fafb); }
.impact-model-group h4, .impact-cycle h4 { margin: 4px 0; }
.impact-model-group h4 small { font-size: 12px; font-weight: normal; color: var(--color-text-secondary, #546374); }
.model-preview { padding: 16px; margin: 18px 0; border: 1px solid #8596a0; border-radius: 10px; }
.model-preview h3 { margin-top: 0; }
.model-query-preview { padding: 18px; margin: 18px 0; border: 1px solid #8596a0; border-radius: 10px; }
.model-query-preview h2 { margin-bottom: 8px; }
.query-sql-label { margin: 12px 0 16px; }
.query-sql-label textarea { min-height: 110px; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; }
.query-result-summary { margin: 16px 0 8px; }
.query-result-summary span { margin-left: 8px; }
.query-result-table { max-height: 420px; }
.query-result-table th { position: sticky; top: 0; background: var(--color-bg-elevated, #f7fafb); }
.model-dependencies { padding: 16px; margin: 18px 0; border: 1px solid #8596a0; border-radius: 10px; }
.model-dependencies h3 { margin-top: 0; }
.model-dependencies h4 { margin: 4px 0 8px; }
.model-dependencies > .controls { margin-bottom: 8px; }
.model-dependencies .error button { margin-left: 8px; }
.saved-dependency-model-list { margin: 12px 0; }
.saved-dependency-model-list h3 { margin: 0 0 8px; }
.saved-dependency-model-list ul { display: flex; flex-wrap: wrap; gap: 8px; margin: 0; padding: 0; list-style: none; }
.saved-dependency-model-list button[aria-pressed="true"] { border-color: #355b75; background: #e6f0f6; }
.saved-model-dictionary { padding: 14px; margin: 16px 0; border: 1px solid #8596a0; border-radius: 8px; }
.saved-model-dictionary-heading { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 10px; }
.saved-model-dictionary-heading h3, .saved-model-dictionary-heading p { margin: 0; }
.saved-model-dictionary .table-wrap { margin-top: 12px; }
.dependency-groups { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px; }
.dependency-groups > section { min-width: 0; padding: 12px; border: 1px solid #8596a0; border-radius: 8px; }
.dependency-groups ul { padding-left: 20px; margin: 0; }
.dependency-link { margin-right: 8px; }
li { padding: 4px 0; overflow-wrap: anywhere; }
details { margin: 16px 0 0; }
summary { cursor: pointer; color: var(--color-accent, #087f8c); margin-bottom: 10px; }
.sql-grid, .batch-grid { display: grid; gap: 14px; }
.sql-grid.split, .batch-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
pre { margin: 0; overflow: auto; max-height: 540px; padding: 14px; border: 1px solid #8596a0; border-radius: 8px; background: var(--color-bg-elevated, #f7fafb); }
fieldset { padding: 12px; border: 1px solid #8596a0; border-radius: 8px; display: grid; gap: 10px; min-width: 0; }
.model-diff-controls { align-items: end; }
.model-diff-controls select { min-width: min(360px, 100%); }
.model-diff-direction { margin-top: 10px; }
.model-sql-diff { padding: 14px; margin: 16px 0; border: 1px solid #8596a0; border-radius: 8px; }
.model-sql-diff h3 { margin-top: 0; }
.model-sql-diff .note, .model-sql-diff .error { margin: 8px 0; }
.sql-line-diff pre { max-height: 480px; }
.sql-line-diff code { display: block; white-space: pre; }
.sql-diff-line-added, .sql-diff-line-removed, .sql-diff-line-context { display: block; }
.sql-diff-line-added { color: #176b3a; background: #e6f5eb; }
.sql-diff-line-removed { color: #a32929; background: #fbeaea; }
.diff-summary { display: grid; grid-template-columns: repeat(4, minmax(90px, 1fr)); gap: 10px; margin: 20px 0; }
.diff-summary div { display: grid; gap: 3px; padding: 12px; border: 1px solid #8596a0; border-radius: 8px; background: var(--color-bg-elevated, #f7fafb); }
.diff-summary strong { font-size: 22px; }
.diff-summary span, .diff-value-label { font-size: 12px; color: var(--color-text-secondary, #546374); }
.diff-groups { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 14px; }
.diff-group { min-width: 0; }
.diff-group h3 { margin-top: 0; }
.diff-group h3 small { font-size: 12px; font-weight: normal; color: var(--color-text-secondary, #546374); }
.diff-index { padding: 12px; margin: 16px 0; border: 1px solid #8596a0; border-radius: 8px; }
.diff-index h3 { margin: 8px 0; font-size: 14px; }
.diff-index ul { display: flex; flex-wrap: wrap; gap: 8px 20px; padding-left: 20px; }
.diff-index a { overflow-wrap: anywhere; }
.diff-item { padding: 12px; margin: 10px 0; border: 1px solid #8596a0; border-radius: 8px; }
.diff-item:focus { outline: 3px solid var(--color-accent, #136f63); outline-offset: 3px; }
.diff-item-heading { display: flex; align-items: start; gap: 8px; overflow-wrap: anywhere; }
.change-badge { flex: none; padding: 2px 6px; border-radius: 5px; font-size: 12px; color: white; background: #546374; }
.change-added { background: #26734d; }
.change-removed { background: #b14236; }
.change-modified { background: #946e1f; }
.diff-impact-preview { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; padding: 10px; margin-top: 10px; border-left: 3px solid var(--color-accent, #087f8c); background: var(--color-bg-elevated, #f7fafb); }
.diff-impact-preview > .note { margin: 0; }
.diff-impact-preview > .error, .diff-impact-result { flex-basis: 100%; min-width: 0; margin: 0; }
.diff-impact-result { padding-top: 4px; }
.diff-impact-result > p { margin: 6px 0; }
.diff-impact-result ul { max-height: 200px; overflow: auto; padding-left: 22px; margin: 6px 0 0; }
.diff-impact-result code { overflow-wrap: anywhere; }
.diff-values { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px; margin-top: 10px; }
.diff-values > div { min-width: 0; }
.diff-values > div:only-child { grid-column: 1 / -1; }
.diff-values pre { margin-top: 4px; max-height: 180px; padding: 8px; font-size: 12px; white-space: pre-wrap; overflow-wrap: anywhere; }
@media (max-width: 680px) {
  .studio { padding: 0 12px 40px; }
  .panel { padding: 14px; }
  .sql-grid.split, .batch-grid { grid-template-columns: minmax(0, 1fr); }
  .diff-summary { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .diff-groups { grid-template-columns: minmax(0, 1fr); }
  .dependency-groups { grid-template-columns: minmax(0, 1fr); }
  .diff-values { grid-template-columns: minmax(0, 1fr); }
}
</style>
