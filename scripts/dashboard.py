"""Offline private Vietnamese dashboard generator. All untrusted metadata is HTML escaped."""
from __future__ import annotations
import base64
from html import escape
from pathlib import Path
from datetime import datetime
from zoneinfo import ZoneInfo

FONTDIR=Path(__file__).resolve().parent.parent/"assets/fonts"
STAGES={"legacy_file_checked":"Tệp cũ đã kiểm tra","legacy_subtitles_need_review":"Tệp cũ cần sửa phụ đề","qa_needed":"Chưa có QA mới","historical":"Tham chiếu cũ","editorial_review":"Chờ duyệt nội dung",
        "archive_needed":"Chờ lưu trữ riêng","archived":"Đã ghi nhận lưu trữ","revision_needed":"Cần chỉnh sửa",
        "rejected":"Đã loại có lý do","duplicate":"Trùng nội dung"}
ACTIONS={"repair_recovered_subtitles":"Sửa phụ đề các clip được cảnh báo; giữ tệp HQ đã phục hồi","review_legacy_files_and_source_binding":"Duyệt toàn bộ nội dung và xác nhận nguồn trước khi lập lịch","reconcile_active_run":"Đối chiếu lượt chạy đang hoạt động",
         "prepare_or_recover_transcript":"Kiểm tra nguồn và tạo hoặc khôi phục transcript",
         "review_all_pending_windows":"Duyệt đủ các cửa sổ chưa hoàn tất",
         "review_visual_followups":"Kiểm tra các đoạn chỉ có hình ảnh",
         "recover_existing_artifacts_or_qa":"Khôi phục artifact cũ, kiểm tra QA trước khi render lại",
         "resolve_missing_qa":"Đối chiếu QA và tạo kế hoạch chạy lại chỉ cho đoạn còn thiếu",
         "review_revision_needed":"Xử lý đoạn cần chỉnh sửa","review_verified_clips":"Duyệt hình ảnh, âm thanh và phụ đề",
         "archive_approved_clips":"Lưu clip đạt yêu cầu vào nơi riêng được phép",
         "resolve_historical_references":"Đối chiếu các đoạn tham chiếu lịch sử",
         "reviewed_no_new_clips":"Đã duyệt đủ — không có clip mới","production_complete":"Sản xuất đã hoàn tất theo hồ sơ"}
TASK={"queued":"Chờ xử lý","active":"Đang phụ trách","blocked":"Bị chặn","complete":"Hoàn tất","cancelled":"Đã hủy"}
RUN={"completed":"Đã kết thúc","queued":"Chờ chạy","in_progress":"Đang chạy","waiting":"Đang chờ","pending":"Chờ xử lý","requested":"Đã yêu cầu"}
CONCLUSION={"success":"Thành công","failure":"Lỗi","cancelled":"Đã hủy","skipped":"Bỏ qua","timed_out":"Quá hạn","action_required":"Cần xử lý","neutral":"Trung tính","stale":"Cũ","startup_failure":"Lỗi khởi động"}
def e(v):return escape(str(v if v is not None else "—"),quote=True)
def n(v):return f"{v:,}".replace(",",".")
def number(v):return f"{v:,.1f}".replace(",","_").replace(".",",").replace("_",".")
def timecode(sec):
    s=round(sec);return f"{s//3600:02}:{(s//60)%60:02}:{s%60:02}"
def local(s):
    if not s:return "—"
    return datetime.fromisoformat(s.replace("Z","+00:00")).astimezone(ZoneInfo("Asia/Ho_Chi_Minh")).strftime("%d/%m/%Y %H:%M")
def chip(label,kind="muted"):
    return f'<span class="chip {e(kind)}">{e(label)}</span>'
def table(headers,rows,empty="Chưa có dữ liệu"):
    return '<div class="table-wrap"><table><thead><tr>'+''.join(f'<th scope="col">{e(h)}</th>' for h in headers)+'</tr></thead><tbody>'+(''.join(rows) or f'<tr><td colspan="{len(headers)}" class="empty">{e(empty)}</td></tr>')+'</tbody></table></div>'
def tr(*cells,attrs=""):return f'<tr {attrs}>'+''.join(f'<td>{c}</td>' for c in cells)+'</tr>'
def font_css():
    fonts=[]
    for name,weight in (("BeVietnamPro-Regular.ttf",400),("BeVietnamPro-Bold.ttf",700)):
        raw=base64.b64encode((FONTDIR/name).read_bytes()).decode("ascii")
        fonts.append(f'@font-face{{font-family:BeVietnam;src:url(data:font/ttf;base64,{raw}) format("truetype");font-weight:{weight};font-display:swap}}')
    return "".join(fonts)
CSS="""
:root{color-scheme:light;--ink:#132842;--muted:#63758b;--navy:#0c2441;--teal:#137e80;--line:#e2e8f0;--bg:#f4f7fb;--card:#fff;--gold:#a96110}
*{box-sizing:border-box}html{scroll-behavior:smooth}body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.55 BeVietnam,system-ui,sans-serif}
a{color:var(--teal);text-decoration:none}a:focus,button:focus,input:focus,select:focus{outline:3px solid #76bfbf;outline-offset:2px}
header{background:var(--navy);color:white;position:sticky;top:0;z-index:10;box-shadow:0 4px 12px #16355218}
.top{max-width:1440px;margin:auto;padding:16px 36px;display:flex;align-items:center;gap:26px;justify-content:space-between}
.brand{display:flex;align-items:center;gap:11px;white-space:nowrap;font-weight:700;letter-spacing:-.2px}.mark{width:36px;height:36px;background:#2a9c9a;color:white;border-radius:9px;display:grid;place-items:center;font-size:16px;font-weight:700}
nav{display:flex;gap:20px;flex-wrap:wrap}nav a{color:#d0dce8;font-size:13px}nav a:hover{color:white;text-decoration:underline}.stamp{color:#beccd9;font-size:11px;text-align:right}
main{max-width:1440px;margin:auto;padding:32px 36px 56px}section{scroll-margin-top:100px;margin-bottom:26px}
h1{font-size:30px;letter-spacing:-1px;line-height:1.2;margin:0 0 10px}h2{font-size:18px;margin:0;letter-spacing:-.3px}h3{font-size:14px;margin:0 0 5px}.muted{color:var(--muted);font-size:12px}
.heading{display:flex;align-items:end;justify-content:space-between;gap:15px;margin-bottom:22px}.heading p{margin:0;color:var(--muted)}.status{color:#22696c;background:#e5f3f2;border:1px solid #cce7e5;padding:8px 12px;border-radius:8px;font-size:12px;white-space:nowrap}
.kpis{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:15px}.kpi{background:var(--card);border:1px solid var(--line);border-radius:13px;padding:19px 18px;min-width:0;box-shadow:0 2px 6px #13284206}
.kpi .label{color:#65758b;font-size:12px;font-weight:700}.kpi strong{font-size:34px;letter-spacing:-1px;line-height:1.2;display:block;margin:8px 0 5px;font-variant-numeric:tabular-nums}.kpi p{margin:0;font-size:11px;color:var(--muted)}
.split{display:grid;grid-template-columns:1.2fr 1fr;gap:16px}.panel{background:var(--card);border:1px solid var(--line);border-radius:13px;padding:22px;box-shadow:0 2px 6px #13284206;min-width:0}
.section-heading{display:flex;align-items:center;justify-content:space-between;gap:10px;margin-bottom:16px}.note{background:#fff9eb;border:1px solid #f3e1bf;color:#754900;padding:13px 16px;border-radius:9px;font-size:13px;margin:0 0 16px}
.progress{margin:15px 0}.progress .row{display:flex;justify-content:space-between;font-size:12px;margin-bottom:6px;gap:10px}.bar{height:9px;background:#edf1f5;border-radius:99px;overflow:hidden}.fill{height:100%;background:#15918e;border-radius:99px}
.legend{display:flex;flex-wrap:wrap;gap:9px 14px;margin-top:14px}.legend span{font-size:11px;color:var(--muted);display:flex;align-items:center;gap:5px}.dot{width:9px;height:9px;border-radius:2px;display:inline-block}.stack{margin-top:12px;display:flex;height:16px;overflow:hidden;border-radius:6px;background:#edf1f5}.stack>span{height:100%}
.source{padding:14px 0;border-top:1px solid var(--line)}.source:first-of-type{padding-top:0;border-top:0}.source-top{display:flex;justify-content:space-between;align-items:start;gap:8px}.source p{margin:8px 0 0}.action{font-weight:700;color:#936018;font-size:13px}.detail{margin-top:8px;font-size:12px;color:var(--muted)}details summary{cursor:pointer;font-weight:700;color:var(--teal)}details p{word-break:break-word;margin:8px 0}
.chip{display:inline-block;font-size:11px;font-weight:700;white-space:nowrap;border-radius:6px;padding:4px 7px;background:#eef2f7;color:#52657b}.chip.green{background:#e7f4eb;color:#1c7044}.chip.amber{background:#fff1d9;color:#926118}.chip.blue{background:#e8f1fc;color:#2b5fa1}.chip.red{background:#fbe9e9;color:#af3737}
.table-wrap{overflow:auto;border:1px solid var(--line);border-radius:8px}table{border-collapse:collapse;width:100%;font-size:12px;text-align:left}th{font-size:11px;color:#6b7e91;background:#f7f9fc;white-space:nowrap}th,td{padding:12px 13px;vertical-align:top;border-bottom:1px solid #eef1f5}tr:last-child td{border-bottom:0}tbody tr:hover{background:#f9fbfd}td:first-child{font-weight:700}.empty{padding:24px;text-align:center;color:var(--muted);font-weight:400!important}
.resources{display:grid;grid-template-columns:repeat(3,1fr);gap:12px;margin-bottom:16px}.resource{background:#f8fafc;border-radius:8px;padding:13px}.resource b{display:block;font-size:21px;margin-bottom:2px;font-variant-numeric:tabular-nums}.resource span{font-size:11px;color:var(--muted)}
.filters{display:flex;flex-wrap:wrap;gap:10px;margin:0 0 12px;align-items:center}.filters label{display:flex;flex-direction:column;gap:4px;color:var(--muted);font-size:11px;min-width:140px}.filters label:first-child{flex:1;min-width:180px}input,select{font:inherit;color:var(--ink);background:white;border:1px solid #d4deea;border-radius:7px;padding:9px 10px;width:100%}button{border:1px solid #c9dce0;background:#e8f4f4;color:#126e71;padding:9px 13px;border-radius:7px;cursor:pointer;font:inherit;font-size:12px;font-weight:700;align-self:end}button:hover{background:#d4eeee}.results{font-size:12px;color:var(--muted);margin:8px 0}.id{font-size:10px;color:var(--muted);font-family:monospace;overflow-wrap:anywhere}footer{font-size:11px;color:var(--muted);text-align:center}
@media(max-width:900px){.top{padding:12px 18px;flex-wrap:wrap;gap:8px}.top nav{order:3;width:100%;gap:16px}.stamp{font-size:10px}main{padding:24px 18px}.split{grid-template-columns:1fr}.kpis{grid-template-columns:repeat(2,1fr)}section{scroll-margin-top:130px}.heading{align-items:start;flex-direction:column}.panel{padding:17px}}@media(max-width:450px){h1{font-size:24px}.kpi{padding:14px}.kpi strong{font-size:27px}.resources{grid-template-columns:1fr}.stamp{display:none}.top nav{gap:12px}.top nav a{font-size:11px}.filters label{min-width:120px}.source-top{flex-direction:column}}
@media print{header{position:static}nav,.filters{display:none}main{max-width:none;padding:12px}.panel,.kpi{break-inside:avoid}.table-wrap{overflow:visible}body{background:white}}
"""
JS="""
document.addEventListener('DOMContentLoaded',()=>{
const search=document.getElementById('query'),stage=document.getElementById('stage'),source=document.getElementById('source'),rows=[...document.querySelectorAll('#clips tbody tr[data-stage]')],count=document.getElementById('results');
const norm=s=>s.toLocaleLowerCase('vi').normalize('NFD').replace(/\\p{Diacritic}/gu,'').replace(/đ/g,'d');
function apply(){let visible=0;const q=norm(search.value.trim());rows.forEach(r=>{const show=(!q||norm(r.textContent).includes(q))&&(!stage.value||r.dataset.stage===stage.value)&&(!source.value||r.dataset.source===source.value);r.hidden=!show;if(show)visible++});count.textContent=visible+' / '+rows.length+' đoạn';}
search.addEventListener('input',apply);stage.addEventListener('change',apply);source.addEventListener('change',apply);document.getElementById('reset').addEventListener('click',()=>{search.value='';stage.value='';source.value='';apply()});apply();
});
"""
def render(data):
    from brand_profile import configured,legacy
    profile=configured() or legacy();name=e(profile["name"]);mark=e(profile["name"][:2].upper())
    s=data["summary"];rc=data["resources"];sources=data["sources"];total=s["spans"];source_names={x["source_id"]:x["title"] or x["tag"] for x in sources}
    kpis=[("Video nguồn",s["sources"],f'{s["queued"]} chờ xử lý · {s["active"]} đang phụ trách'),("Đoạn nội dung",total,"Gồm cả tham chiếu lịch sử"),("Tệp cũ đã kiểm tra",s.get("legacy_recovered",0),"QA tệp độc lập, không thay thế QA nguồn hiện đại"),("Đủ điều kiện lập lịch",s["eligible"],"Đã duyệt, có lưu trữ và điểm hợp lệ")]
    cards="".join(f'<article class="kpi"><div class="label">{e(a)}</div><strong>{n(b)}</strong><p>{e(c)}</p></article>' for a,b,c in kpis)
    bars=""
    for label,val in [("Tệp cũ kiểm tra độc lập",s.get("legacy_recovered",0)),("Có QA kỹ thuật gắn nguồn",s["technical_pass"]),("Đã duyệt nội dung",s["approved"]),("Có hồ sơ lưu trữ",s["archived"]),("Đủ điều kiện lập lịch",s["eligible"]),("Đã xác nhận đăng",s["published"])]:
        pct=100*val/max(total,1);bars+=f'<div class="progress"><div class="row"><span>{e(label)}</span><b>{n(val)}/{n(total)}</b></div><div class="bar" role="progressbar" aria-label="{e(label)}" aria-valuenow="{val}" aria-valuemin="0" aria-valuemax="{max(total,1)}"><div class="fill" style="width:{pct:.2f}%"></div></div></div>'
    colors={"legacy_file_checked":"#3c91a3","legacy_subtitles_need_review":"#d9a54b","qa_needed":"#d9a54b","historical":"#a5afbd","editorial_review":"#567dad","archive_needed":"#58a9b0","archived":"#20966b","revision_needed":"#c96b61","rejected":"#b37c84","duplicate":"#c0c9d4"}
    segments="";legend=""
    for stage,val in data["stages"].items():
        color=colors[stage];segments+=f'<span style="width:{100*val/max(total,1):.3f}%;background:{color}" title="{e(STAGES[stage])}: {val}"></span>'
        legend+=f'<span><i class="dot" style="background:{color}"></i>{e(STAGES[stage])} · {val}</span>'
    src_html=""
    for src in sources:
        cov=src["coverage"];title=src["title"] or src["tag"] or "Nguồn chưa đặt tên";qid=src.get("task_status")
        coverage=f'{cov.get("reviewed",0)}/{cov.get("windows",0)} cửa sổ đã ghi nhận' if cov.get("windows") else "Chưa có hồ sơ quét toàn bộ"
        duration=number(src["duration_seconds"]/60)+" phút" if src["duration_seconds"] else "Chưa có thời lượng"
        missing="".join(f'<p><b>{e(p["job_id"])}</b> · {len(p["indices"])} chỉ số: {e(", ".join(map(str,p["indices"])))}</p>' for p in src["pending_plan_indices"])
        src_html+=f'<article class="source"><div class="source-top"><h3>{e(title)}</h3>{chip(TASK.get(qid,"Chưa vào hàng đợi"),"blue" if qid=="active" else "muted")}</div><div class="muted">{e(duration)} · {e(coverage)} · {src["spans"]} đoạn</div><p class="action">{e(ACTIONS[src["next_action"]])}</p><p class="detail">{e("Nguồn cũ chưa có SHA-256 được xác nhận" if src["identity"]=="legacy_tag_unverified" else src["identity"])}</p>'+ (f'<details class="detail"><summary>Chỉ số kế hoạch chưa có QA</summary>{missing}</details>' if missing else '')+'</article>'
    queue_rows=[tr(e(t["title"]),e(t["priority"]),chip(TASK[t["status"]],"blue" if t["status"]=="active" else "muted"),e(t["worker"]),local(t["updated_at"])) for t in data["queue"]]
    art_rows=[tr(e(a["name"]),e(a["run_id"]),number(a["size_bytes"]/1e6)+" MB",local(a["expires_at"]),chip(number(a["days_remaining"])+" ngày","amber" if a["days_remaining"]<=7 else "muted")) for a in rc["expiry"]]
    run_rows=[tr(e(x["run_id"]),e(x["job_id"]),e(RUN[x["status"]]),chip(CONCLUSION.get(x["conclusion"],"—"),"green" if x["conclusion"]=="success" else "red" if x["failed_jobs"] else "muted"),e(x["jobs"]),e(x["artifact_count"]),e(local(x["observed_at"]))) for x in rc["runs"]]
    clip_rows=[]
    for c in data["clips"]:
        css="green" if c["stage"]=="archived" else "amber" if c["stage"] in ("legacy_subtitles_need_review","qa_needed","revision_needed","archive_needed") else "muted"
        clip_rows.append(tr(e(c["title"])+f'<div class="id">{e(c["clip_id"])}</div>',e(source_names.get(c["source_id"],"—")),e(timecode(c["start"])+" – "+timecode(c["end"])),e(round(c["end"]-c["start"]))+" giây",chip(STAGES[c["stage"]],css),e(c["score"]),chip("Có","green") if c["eligible"] else "—",attrs=f'data-stage="{e(c["stage"])}" data-source="{e(c["source_id"])}"'))
    stage_options="".join(f'<option value="{e(k)}">{e(v)}</option>' for k,v in STAGES.items())
    src_options="".join(f'<option value="{e(k)}">{e(v)}</option>' for k,v in source_names.items())
    known_minutes="Chưa có" if rc["known_job_minutes"] is None else number(rc["known_job_minutes"])+" phút"
    learning=data["learning"]
    return f"""<!doctype html><html lang="vi"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>{name} · AutoClip Operations</title><style>{font_css()}{CSS}</style></head><body>
<header><div class="top"><div class="brand"><span class="mark">{mark}</span>AutoClip Operations</div><nav aria-label="Điều hướng"><a href="#overview">Tổng quan</a><a href="#queue">Hàng đợi</a><a href="#resources">Tài nguyên</a><a href="#clips">Kho video</a></nav><div class="stamp">V2.7 · Dữ liệu chụp lúc<br>{e(local(data["generated_at"]))} (VN)</div></div></header>
<main><section id="overview"><div class="heading"><div><h1>Trung tâm vận hành video</h1><p>Theo dõi chất lượng, tiến độ và công việc tiếp theo của Hermes.</p></div><span class="status">Báo cáo riêng tư · Chỉ đọc</span></div><div class="kpis">{cards}</div></section>
<section class="split"><article class="panel"><div class="section-heading"><h2>Tiến độ sản xuất</h2><span class="muted">{total} đoạn</span></div>{bars}<h3>Trạng thái kho nội dung</h3><div class="stack">{segments}</div><div class="legend">{legend}</div></article>
<article class="panel"><div class="section-heading"><h2>Việc cần làm tiếp</h2><span class="muted">{len(sources)} nguồn</span></div>{src_html or '<p class="empty">Chưa có nguồn.</p>'}<p class="note">Không chạy lại hàng loạt khi đã có artifact. Chỉ tính QA sau khi xác minh từng clip. Chưa có lịch đăng thật nếu chưa đủ điều kiện.</p></article></section>
<section class="panel" id="queue"><div class="section-heading"><h2>Hàng đợi nhiều video nguồn</h2><span class="muted">Một tác vụ được nhận tại một thời điểm</span></div>{table(["Nguồn","Ưu tiên","Trạng thái","Người phụ trách","Cập nhật (VN)"],queue_rows,"Chưa có tác vụ được thêm.")}<p class="muted">Hàng đợi là metadata; không tự dispatch hay thay đổi workflow.</p></section>
<section class="panel" id="resources"><div class="section-heading"><h2>Tài nguyên và lượt chạy</h2><span class="muted">Theo lần kiểm tra gần nhất</span></div><div class="resources"><div class="resource"><b>{rc["observed_artifacts"]}</b><span>Artifact được quan sát</span></div><div class="resource"><b>{number(rc["nonexpired_observed_bytes"]/1e6)} MB</b><span>Dung lượng báo cáo chưa qua hạn</span></div><div class="resource"><b>{e(known_minutes)}</b><span>Phút job có timestamp đầy đủ</span></div></div>
<h3>Lượt chạy đã ghi nhận</h3>{table(["Run ID","Job ID","Trạng thái","Kết quả","Jobs","Artifact","Quan sát (VN)"],run_rows)}
<h3 style="margin-top:18px">Artifact và hạn lưu trữ</h3>{table(["Tên","Run ID","Dung lượng","Hết hạn (VN)","Còn lại"],art_rows)}<p class="muted">Snapshot metadata, không xác nhận file còn tải được. Tổng thời gian job không phải phút bị tính phí; thiếu timestamp hoặc phân trang thì không phải tổng đầy đủ.</p>
</section><section class="panel"><div class="section-heading"><h2>Phản hồi hiệu suất V2.5</h2><span class="muted">Chỉ bài đăng đã xác nhận</span></div><div class="resources"><div class="resource"><b>{learning["publications"]}</b><span>Bài đăng xác nhận</span></div><div class="resource"><b>{learning["tracked_posts"]}</b><span>Bài có dữ liệu</span></div><div class="resource"><b>{sum(x["due"] for x in learning["windows"].values())}</b><span>Mốc 7/28 ngày cần thu thập</span></div></div></section>
<section class="panel" id="clips"><div class="section-heading"><h2>Kho video</h2><span class="muted">Danh sách theo timestamp nguồn</span></div><div class="filters"><label>Tìm nội dung<input id="query" placeholder="Ví dụ: Hermes, website, SEO" type="search"></label><label>Trạng thái<select id="stage"><option value="">Tất cả</option>{stage_options}</select></label><label>Nguồn<select id="source"><option value="">Tất cả</option>{src_options}</select></label><button type="button" id="reset">Xóa bộ lọc</button></div><p class="results" id="results" aria-live="polite">{total} đoạn</p>{table(["Tiêu đề","Nguồn","Vị trí","Dài","Trạng thái","Điểm","Đủ lịch"],clip_rows,"Chưa có clip.")}</section><footer>{name} · AutoClip Worker V2.7 · Không tải media, không đăng bài, không gửi dữ liệu ra ngoài.</footer></main><script>{JS}</script></body></html>"""
