# -*- coding: utf-8 -*-
"""留在部署机上看的报告（开发方案第 10.6 节）：一个可以离线打开的 HTML，外加 CSV。

HTML 里的样式和脚本全部内联，不引用任何外部资源，双击就能用浏览器打开。数据以 JSON 形式嵌在页面里，
由页面脚本做筛选、排序和翻页（几万行也不卡）。只用标准库。
"""
from __future__ import annotations

import csv
import html
import json

from amd.diff import result as R

FLAG_ZH = {R.RENAMED: "改名", R.LAYER_CHANGED: "图层变了", R.SHADER_CHANGED: "材质变了", R.VISIBILITY_CHANGED: "显示隐藏变了",
           R.REPARENTED: "换了上级组", R.NORMAL_FLIPPED: "法线翻转", R.NEEDS_REVIEW: "待复核"}
KIND_ZH = {"surface": "曲面", "shell": "壳", "face": "平面", "subdiv": "细分曲面", "curve": "曲线", "mesh": "网格"}
COLUMNS = ("类别", "对象路径（新文件）", "标记", "最大偏差 mm", "RMS mm", "法线夹角 度", "边界偏差 mm", "种类",
           "旧文件里的路径", "配对置信度", "备注")


def _num(x, sig=6):
    return "" if x is None else float("%.*g" % (sig, x))


def rows(result):
    """每个对象一行，顺序和 COLUMNS 一致。"""
    out = []
    for it in result.items:
        m = it.metrics or {}
        out.append([R.STATUS_ZH[it.status], it.new_path or "", "、".join(FLAG_ZH[f] for f in it.flags), _num(it.max_dev),
                    _num(m.get("base_rms")), _num(m.get("normal_max")), _num(m.get("boundary_max")),
                    KIND_ZH.get(it.kind, it.kind), it.old_path or "", _num(it.confidence, 3), it.note or ""])
    return out


def write_csv(result, path):
    """Excel 能直接打开的 CSV（带 BOM 的 UTF-8）。"""
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(COLUMNS)
        w.writerows(rows(result))


_CSS = """
body{font:14px/1.5 "Microsoft YaHei","Segoe UI",sans-serif;margin:0;background:#f4f5f7;color:#1f2328}
header{background:#1f2937;color:#fff;padding:14px 24px}h1{font-size:18px;margin:0 0 4px}header div{opacity:.8;font-size:12px}
main{padding:16px 24px}.cards{display:flex;flex-wrap:wrap;gap:10px;margin-bottom:14px}
.card{background:#fff;border-radius:6px;padding:10px 16px;min-width:92px;box-shadow:0 1px 2px rgba(0,0,0,.08);cursor:pointer;border:2px solid transparent}
.card.on{border-color:#2563eb}.card b{display:block;font-size:22px}.card span{font-size:12px;color:#57606a}
.bar{display:flex;flex-wrap:wrap;gap:10px;align-items:center;margin-bottom:10px}
input[type=text]{padding:6px 10px;border:1px solid #c9ced6;border-radius:4px;min-width:280px}
button{padding:5px 12px;border:1px solid #c9ced6;border-radius:4px;background:#fff;cursor:pointer}
table{border-collapse:collapse;width:100%;background:#fff;box-shadow:0 1px 2px rgba(0,0,0,.08)}
th,td{padding:5px 8px;border-bottom:1px solid #e5e7eb;text-align:left;vertical-align:top;font-size:13px}
th{background:#eef0f3;cursor:pointer;white-space:nowrap;position:sticky;top:0}td.n{text-align:right;white-space:nowrap}
td.p{word-break:break-all;max-width:520px}.s{display:inline-block;padding:0 8px;border-radius:10px;color:#fff;font-size:12px;white-space:nowrap}
.UNCHANGED{background:#9ca3af}.WITHIN_TOL{background:#6b7280}.MOVED{background:#2563eb}.GEOMETRY_MODIFIED{background:#ea580c}
.TRIM_MODIFIED{background:#ca8a04}.ADDED{background:#16a34a}.DELETED{background:#dc2626}
details{background:#fff;border-radius:6px;padding:8px 14px;margin-top:14px;box-shadow:0 1px 2px rgba(0,0,0,.08)}
pre{white-space:pre-wrap;font-size:12px;margin:6px 0}.muted{color:#57606a;font-size:12px}
"""

_JS = """
var D=JSON.parse(document.getElementById('data').textContent),S=D.statuses,rows=D.rows,PAGE=200;
var st={on:{},q:'',review:false,sort:3,desc:true,page:0};
D.default_on.forEach(function(k){st.on[k]=true});
function esc(s){return String(s).replace(/[&<>]/g,function(c){return {'&':'&amp;','<':'&lt;','>':'&gt;'}[c]})}
function view(){var q=st.q.toLowerCase();var v=rows.filter(function(r){
 if(!st.on[r[0]])return false; if(st.review&&r[3].indexOf('待复核')<0)return false;
 if(q&&(r[2]+' '+r[9]+' '+r[3]+' '+r[11]).toLowerCase().indexOf(q)<0)return false; return true});
 var c=st.sort,d=st.desc?-1:1;v.sort(function(a,b){var x=a[c],y=b[c];if(x===''&&y!=='')return 1;if(y===''&&x!=='')return -1;
 return x<y?-d:x>y?d:0});return v}
function draw(){var v=view(),n=Math.max(1,Math.ceil(v.length/PAGE));if(st.page>=n)st.page=n-1;
 var h='',a=st.page*PAGE,part=v.slice(a,a+PAGE);
 part.forEach(function(r){h+='<tr><td><span class="s '+r[0]+'">'+S[r[0]]+'</span></td><td class="p">'+esc(r[2]||r[9])+
 '</td><td>'+esc(r[3])+'</td><td class="n">'+r[4]+'</td><td class="n">'+r[5]+'</td><td class="n">'+r[6]+'</td><td class="n">'+r[7]+
 '</td><td>'+esc(r[8])+'</td><td class="p">'+(r[9]&&r[9]!==r[2]?esc(r[9]):'')+'</td><td class="n">'+r[10]+'</td><td>'+esc(r[11])+'</td></tr>'});
 document.getElementById('tb').innerHTML=h;
 document.getElementById('info').textContent='共 '+v.length+' 行，第 '+(st.page+1)+' / '+n+' 页';
 Array.prototype.forEach.call(document.querySelectorAll('.card'),function(e){e.className='card'+(st.on[e.dataset.k]?' on':'')})}
function tog(k){st.on[k]=!st.on[k];st.page=0;draw()}
function srt(c){if(st.sort===c)st.desc=!st.desc;else{st.sort=c;st.desc=c>=4&&c<=7}draw()}
function pg(d){st.page=Math.max(0,st.page+d);draw()}
document.getElementById('q').addEventListener('input',function(e){st.q=e.target.value;st.page=0;draw()});
document.getElementById('rv').addEventListener('change',function(e){st.review=e.target.checked;st.page=0;draw()});
draw();
"""


def write_html(result, path, title="Alias 模型差异报告", info=None, sections=None):
    """info: [(名称, 值)] 显示在页头下面；sections: [(标题, [行])] 折叠显示的附加信息（各阶段用时、导出结果等）。"""
    cnt = result.counts()
    data_rows = []
    for it, r in zip(result.items, rows(result)):
        data_rows.append([it.status, 0] + r[1:])          # 第 0 列放状态代码（筛选、着色用），后面和 COLUMNS 对齐
    data = {"statuses": R.STATUS_ZH, "rows": data_rows,
            "default_on": [s for s in R.STATUSES if s not in (R.UNCHANGED,)]}
    cards = "".join('<div class="card" data-k="%s" onclick="tog(\'%s\')"><b>%d</b><span>%s</span></div>' % (
        s, s, cnt[s], R.STATUS_ZH[s]) for s in R.STATUSES)
    # 列号对应 data_rows：0 状态、2 路径、3 标记、4 最大偏差、5 RMS、6 法线、7 边界、8 种类、9 旧路径、10 置信度、11 备注
    head = "".join('<th onclick="srt(%d)">%s</th>' % (c, html.escape(n)) for c, n in zip(
        (0, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11), COLUMNS))
    meta = "".join("<div>%s：%s</div>" % (html.escape(str(k)), html.escape(str(v))) for k, v in (info or []))
    extra = "".join("<details><summary>%s</summary><pre>%s</pre></details>" % (
        html.escape(t), html.escape("\n".join(lines))) for t, lines in (sections or []))
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    doc = ("<!DOCTYPE html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\"><title>%s</title><style>%s</style></head><body>"
           "<header><h1>%s</h1>%s</header><main><div class=\"cards\">%s</div>"
           "<div class=\"bar\"><input type=\"text\" id=\"q\" placeholder=\"按名称、标记或备注筛选\">"
           "<label><input type=\"checkbox\" id=\"rv\"> 只看待复核（共 %d 个）</label>"
           "<button onclick=\"pg(-1)\">上一页</button><button onclick=\"pg(1)\">下一页</button><span id=\"info\" class=\"muted\"></span>"
           "<span class=\"muted\">点上面的数字卡片可以显示或隐藏某一类；点表头排序。仅属性变化 %d 个。</span></div>"
           "<table><thead><tr>%s</tr></thead><tbody id=\"tb\"></tbody></table>%s</main>"
           "<script type=\"application/json\" id=\"data\">%s</script><script>%s</script></body></html>") % (
        html.escape(title), _CSS, html.escape(title), meta, cards, cnt["NEEDS_REVIEW"], cnt["ATTR_ONLY"], head, extra, payload, _JS)
    with open(path, "w", encoding="utf-8") as f:
        f.write(doc)
