"""Self-contained HTML rendering for a cohort result."""
from __future__ import annotations

import html
import json
from typing import Any


def render_html(result: dict[str, Any], title: str = "Customer Cohort Explorer") -> str:
    """Render an offline report with metric switching and CSV/SQL downloads."""
    payload = json.dumps({"rows": result["rows"], "csv": result["csv"], "sql": result["sql"]}, ensure_ascii=False)
    payload = payload.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    cohort_count = len(result["cohort_months"])
    latest_month = html.escape(result["latest_month"] or "")
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(title)}</title>
<style>
:root{{font:15px/1.45 system-ui,-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;color:#172033;background:#f4f7fb}}
body{{max-width:1120px;margin:36px auto;padding:0 20px}}header{{display:flex;justify-content:space-between;align-items:end;gap:20px;flex-wrap:wrap}}
h1{{font-size:28px;margin:0}}p{{color:#526078}}.controls{{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin:24px 0}}
select,button{{font:inherit;border:1px solid #cbd5e1;border-radius:8px;background:white;padding:9px 12px;color:#172033}}
button{{cursor:pointer}}button:hover{{background:#edf4ff}}.notice{{background:#fff8e5;border:1px solid #f1d48a;border-radius:8px;padding:10px 12px;color:#72530a}}
.table-wrap{{overflow:auto;background:white;border:1px solid #dbe2ec;border-radius:12px}}table{{border-collapse:separate;border-spacing:2px;min-width:100%}}
th,td{{padding:10px 12px;text-align:right;white-space:nowrap}}th{{background:#eef2f7;font-size:13px;position:sticky;top:0}}th:first-child,td:first-child{{text-align:left;position:sticky;left:0;background:#fff;z-index:1}}
td.cell{{border-radius:5px;min-width:68px}}td.incomplete{{outline:2px dashed #bb8612;outline-offset:-3px}}td.empty{{color:#8792a5}}
.key{{font-size:13px;color:#667085}}.badge{{font-size:12px;color:#8a5a00}}footer{{margin:20px 0;color:#667085;font-size:13px}}
</style></head><body>
<header><div><h1>{html.escape(title)}</h1><p>{result['customer_count']} customers · {cohort_count} monthly cohorts</p></div>
<p>Latest observed month: <strong>{latest_month}</strong> (incomplete)</p></header>
<div class="notice">The latest observed month is treated as incomplete; the newest cohort is also marked incomplete.</div>
<div class="controls"><label for="metric">View </label><select id="metric"><option value="returning_customers">Returning customers</option><option value="retention_rate">Retention rate</option><option value="repeat_revenue">Repeat-purchase revenue</option></select>
<button id="download-csv">Download cohort CSV</button><button id="download-sql">Download DuckDB SQL</button><span class="key">Dashed cells mark incomplete observation periods.</span></div>
<div class="table-wrap"><table id="heatmap" aria-label="Monthly customer retention heatmap"></table></div>
<footer>Age 0 is the first-purchase cohort baseline. Repeat-purchase revenue starts after the cohort month.</footer>
<script id="cohort-data" type="application/json">{payload}</script>
<script>
const data=JSON.parse(document.getElementById('cohort-data').textContent), metric=document.getElementById('metric');
function esc(s){{return String(s).replace(/[&<>"']/g,c=>({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}}[c]))}}
function render(){{
 const rows=data.rows, cohorts=[...new Set(rows.map(r=>r.cohort_month))], maxAge=Math.max(0,...rows.map(r=>r.age_month)), key=metric.value;
 const table=document.getElementById('heatmap');let out='<thead><tr><th>Cohort month</th><th>Customers</th>';
 for(let age=0;age<=maxAge;age++)out+=`<th>Month ${{age}}</th>`;out+='</tr></thead><tbody>';
 for(const cohort of cohorts){{const group=rows.filter(r=>r.cohort_month===cohort), size=group[0].cohort_size;
   out+=`<tr><th>${{esc(cohort)}} ${{group[0].cohort_complete?'':'<span class="badge">incomplete</span>'}}</th><td>${{size}}</td>`;
   for(let age=0;age<=maxAge;age++){{const r=group.find(x=>x.age_month===age);if(!r){{out+='<td class="cell empty">—</td>';continue}}
     const val=r[key], shown=key==='retention_rate'?`${{(100*val).toFixed(1)}}%`:key==='repeat_revenue'?new Intl.NumberFormat(undefined,{{maximumFractionDigits:2}}).format(val):val;
     const strength=Math.max(0,Math.min(1,key==='retention_rate'?val:key==='repeat_revenue'?val/(Math.max(1,...rows.map(x=>x.repeat_revenue))):val/Math.max(1,size)));
     const alpha=.08+.42*strength, klass=r.period_complete?'':' incomplete';
     out+=`<td class="cell${{klass}}" title="${{esc(r.activity_month)}}${{r.period_complete?'':' · incomplete'}} · ${{shown}}" style="background:rgba(36,113,163,${{alpha}})">${{shown}}${{r.period_complete?'':' *'}}</td>`;
   }}out+='</tr>';
 }}table.innerHTML=out+'</tbody>';
}}
function download(name,text,type){{const url=URL.createObjectURL(new Blob([text],{{type}})),a=document.createElement('a');a.href=url;a.download=name;a.click();URL.revokeObjectURL(url)}}
metric.addEventListener('change',render);document.getElementById('download-csv').onclick=()=>download('cohort-table.csv',data.csv,'text/csv;charset=utf-8');
document.getElementById('download-sql').onclick=()=>download('cohort-table.sql',data.sql,'text/sql;charset=utf-8');render();
</script></body></html>"""
