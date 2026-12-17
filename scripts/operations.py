#!/usr/bin/env python3
"""V2.6 private operations queue, evidence-based status and resource reports. Never dispatches jobs."""
from __future__ import annotations
import argparse
import datetime as dt
import json
import math
import re
from collections import Counter
from pathlib import Path
from zoneinfo import ZoneInfo
from catalog import DEFAULT, load, save, transaction, read, sha, now, bounded, source_id, state, publication_history
from source_identity import sha256_file, valid_sha
from publishing import policy, candidate_rows, active_assessment
from learning import status as learning_status, config as learning_config

TASK_STATES=("queued","active","blocked","complete","cancelled")
ACTIVE_RUN=("queued","in_progress","waiting","pending","requested")
RUN_STATES=ACTIVE_RUN+("completed",)
CONCLUSIONS=("success","failure","cancelled","skipped","timed_out","action_required","neutral","stale","startup_failure")
TAG=re.compile(r"src-[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
IDENT=re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
TZ=ZoneInfo("Asia/Ho_Chi_Minh")
def clock():return dt.datetime.now(dt.timezone.utc)
def stamp(s):
    if not isinstance(s,str):raise ValueError("ISO timestamp required")
    t=dt.datetime.fromisoformat(s.replace("Z","+00:00"))
    if t.tzinfo is None:raise ValueError("Timezone required")
    return t.astimezone(dt.timezone.utc)
def numeric_id(v):
    if type(v) is int:v=str(v)
    if not isinstance(v,str) or not re.fullmatch(r"[1-9][0-9]{0,19}",v):raise ValueError("Valid numeric GitHub ID required")
    return v
def nonneg(v,limit=10**15):
    if type(v) not in (int,float) or not math.isfinite(v) or not 0<=v<=limit:raise ValueError("Invalid nonnegative numeric value")
    return v
def ops(db,create=False):
    data=db.setdefault("operations",{"version":1,"tasks":{},"runs":{}}) if create else db.get("operations",{"version":1,"tasks":{},"runs":{}})
    if data.get("version")!=1:raise ValueError("Unknown operations version")
    return data
def task_id(sid):return "task-"+sha(sid)[:24]
def source_for_tag(db,tag):
    if not isinstance(tag,str) or not TAG.fullmatch(tag):raise ValueError("Use a same-repo src-* release tag")
    sources=[s for s in db["sources"].values() if tag in s["tags"]]
    if len(sources)>1:raise ValueError("Source tag ambiguous; reconcile identities first")
    return sources[0] if sources else None
def enqueue(db,tag,title,priority=50,file=None):
    src=source_for_tag(db,tag)
    if type(priority) is not int or not 0<=priority<=100:raise ValueError("Priority 0–100")
    h=sha256_file(file) if file else None
    if src:
        known=src.get("source_sha256") or src.get("observed_sha256")
        if h and (not known or known!=h):raise ValueError("Cannot bind a new file to a legacy or different source; reconcile first")
        sid=src["source_id"];h=known
    elif h:sid=source_id({"source_tag":tag,"source_sha256":h},db["repository"])
    else:raise ValueError("Unknown tag: provide the actual local source file; no upload performed")
    data=ops(db,True)
    for t in data["tasks"].values():
        if t["source_tag"]==tag and t["source_id"]!=sid:raise ValueError("Tag already assigned to different source bytes")
    uid=task_id(sid)
    if uid in data["tasks"]:return {"task_id":uid,"status":data["tasks"][uid]["status"],"existing":True}
    desc=bounded(title,180) or bounded((src or {}).get("title"),180) or tag
    t=dict(task_id=uid,source_id=sid,source_tag=tag,title=desc,source_sha256=h,
           local_source_bytes=Path(file).stat().st_size if file else None,priority=priority,status="queued",
           created_at=now(),updated_at=now(),worker=None,history=[])
    data["tasks"][uid]=t
    return {"task_id":uid,"status":"queued","existing":False}
def task(db,uid):
    try:return ops(db)["tasks"][uid]
    except KeyError:raise ValueError("Unknown task") from None
def event(t,status,actor,reason):
    t["history"].append(dict(previous=t["status"],status=status,actor=actor,reason=reason,at=now()))
    t["status"]=status;t["updated_at"]=now()
def active_runs(db,sid=None):
    return [r for r in ops(db)["runs"].values() if r["status"] in ACTIVE_RUN and (sid is None or r["source_id"]==sid)]
def claim(db,worker):
    worker=bounded(worker,80)
    if not worker:raise ValueError("Worker required")
    data=ops(db,True)
    active=[t for t in data["tasks"].values() if t["status"]=="active"]
    if active:
        if len(active)==1 and active[0]["worker"]==worker:return dict(task=active[0],status="already_claimed")
        raise ValueError("An active task already exists; reconcile before claiming another")
    if active_runs(db):raise ValueError("A recorded workflow run is still active; reconcile remote status")
    ordered=sorted((t for t in data["tasks"].values() if t["status"]=="queued"),key=lambda t:(-t["priority"],t["created_at"],t["task_id"]))
    if not ordered:return dict(status="empty",task=None)
    t=ordered[0];event(t,"active",worker,"Explicit single-writer claim");t["worker"]=worker
    return dict(status="claimed",task=t,note="No remote job submitted. Check current remote queue/run state first.")
def change(db,uid,action,worker,reason,confirmed_idle=False):
    t=task(db,uid);actor=bounded(worker,80);reason=bounded(reason,240)
    if not actor or not reason:raise ValueError("Actor and reason required")
    st=t["status"]
    if action=="requeue":
        if st!="blocked":raise ValueError("Only blocked tasks can be requeued")
        target="queued"
    elif action=="cancel":
        if st not in ("queued","blocked","active"):raise ValueError("Cannot cancel terminal task")
        target="cancelled"
    else:
        if st!="active" or actor!=t["worker"]:raise ValueError("Active owner required")
        target={"release":"queued","block":"blocked","finish":"complete"}.get(action)
        if target is None:raise ValueError("Unknown action")
    if st=="active" and actor!=t["worker"]:raise ValueError("Active owner required")
    if st=="active" or target=="complete":
        if not confirmed_idle or active_runs(db,t["source_id"]):raise ValueError("Reconcile real remote queue and runs; explicit idle confirmation required")
    if target=="complete":
        src=source_summary(db,t["source_id"],{})
        if src["next_action"] not in ("production_complete","reviewed_no_new_clips"):
            raise ValueError("Source still has unresolved production evidence: "+src["next_action"])
    event(t,target,actor,reason);t["worker"]=None
    return dict(task_id=uid,status=target)
def run_receipt(db,raw,reviewer,confirmed=False,as_of=None,job=None):
    """Import normalized remote metadata only; observation never upgrades clip QA."""
    reviewer=bounded(reviewer,80);at=as_of or clock()
    if not confirmed or not reviewer:raise ValueError("Confirmed actual GitHub metadata and reviewer required")
    required={"version","repository","run_id","source_id","job_id","plan_sha256","status","conclusion","observed_at","jobs","artifacts","jobs_complete","artifacts_complete"}
    if not isinstance(raw,dict) or set(raw)!=required or raw["version"]!=1 or raw["repository"]!=db["repository"]:raise ValueError("Invalid run receipt/repository")
    run_id=numeric_id(raw["run_id"]);sid=raw["source_id"];jid=raw["job_id"];plan=raw["plan_sha256"]
    if sid not in db["sources"] and not any(t["source_id"]==sid for t in ops(db)["tasks"].values()):raise ValueError("Unknown source")
    if not isinstance(jid,str) or not IDENT.fullmatch(jid):raise ValueError("Invalid job ID")
    if plan is not None:
        registered=db["plans"].get(plan)
        if not valid_sha(plan) or not registered or registered["source_id"]!=sid:raise ValueError("Run must reference a registered source plan")
        if registered["job_id"]!=jid:
            from retry_plan import root_plan
            if not job or job.get("job_id")!=jid or root_plan(job)!=plan:raise ValueError("Retry run needs original immutable retry job file")
            from catalog import register_plan
            # Retry registration checks source, original span indices and fingerprints without changing catalog.
            check=register_plan(db,job)
            if not check.get("retry"):raise ValueError("Expected registered retry plan")
    elif job:
        if job.get("job_id")!=jid or job.get("operation")!="prepare":raise ValueError("Expected immutable prepare request")
        src=db["sources"].get(sid)
        allowed_tags=(src or {}).get("tags",[])+[t["source_tag"] for t in ops(db)["tasks"].values() if t["source_id"]==sid]
        if job.get("source_tag") not in allowed_tags:raise ValueError("Prepare request source differs")
        known=(src or {}).get("source_sha256") or (src or {}).get("observed_sha256") or next((t.get("source_sha256") for t in ops(db)["tasks"].values() if t["source_id"]==sid),None)
        if job.get("source_sha256") and known and job["source_sha256"]!=known:raise ValueError("Prepare fingerprint differs")
    else:raise ValueError("Prepare observations need immutable prepare job file")
    when=stamp(raw["observed_at"])
    if when>at:raise ValueError("Future observation")
    st=raw["status"];conclusion=raw["conclusion"]
    if st not in RUN_STATES or (st=="completed" and conclusion not in CONCLUSIONS) or (st!="completed" and conclusion is not None):raise ValueError("Invalid run state/conclusion")
    if type(raw["jobs_complete"]) is not bool or type(raw["artifacts_complete"]) is not bool:raise ValueError("Explicit listing completeness required")
    jobs=[];seen=set()
    if not isinstance(raw["jobs"],list) or len(raw["jobs"])>300:raise ValueError("Invalid jobs array")
    for j in raw["jobs"]:
        fields={"id","name","status","conclusion","started_at","completed_at"}
        if not isinstance(j,dict) or set(j)!=fields:raise ValueError("Unexpected job fields")
        i=numeric_id(j["id"])
        if i in seen:raise ValueError("Duplicate job ID")
        seen.add(i)
        name=bounded(j["name"],180);js=j["status"];jc=j["conclusion"]
        if not name or js not in RUN_STATES or (js=="completed" and jc not in CONCLUSIONS) or (js!="completed" and jc is not None):raise ValueError("Invalid job status")
        start=stamp(j["started_at"]) if j["started_at"] else None;end=stamp(j["completed_at"]) if j["completed_at"] else None
        if (start and start>when) or (end and (not start or end<start or end>when)) or (end and js!="completed"):raise ValueError("Invalid job times")
        jobs.append(dict(id=i,name=name,status=js,conclusion=jc,started_at=start.isoformat() if start else None,completed_at=end.isoformat() if end else None))
    if st=="completed" and any(j["status"]!="completed" for j in jobs):raise ValueError("Completed run contradicts active jobs")
    artifacts=[];seen=set()
    if not isinstance(raw["artifacts"],list) or len(raw["artifacts"])>500:raise ValueError("Invalid artifacts array")
    for a in raw["artifacts"]:
        if not isinstance(a,dict) or set(a)!={"id","name","size_bytes","expired","expires_at"}:raise ValueError("Unexpected artifact fields")
        i=numeric_id(a["id"])
        if i in seen:raise ValueError("Duplicate artifact ID")
        seen.add(i);name=bounded(a["name"],180)
        if not name or type(a["size_bytes"]) is not int or not 0<=a["size_bytes"]<=10**15 or type(a["expired"]) is not bool:raise ValueError("Invalid artifact metadata")
        expiry=stamp(a["expires_at"]) if a["expires_at"] else None
        artifacts.append(dict(id=i,name=name,size_bytes=a["size_bytes"],expired=a["expired"],expires_at=expiry.isoformat() if expiry else None,observed_at=when.isoformat()))
    rec=dict(run_id=run_id,source_id=sid,job_id=jid,plan_sha256=plan,status=st,conclusion=conclusion,
             observed_at=when.isoformat(),jobs_complete=raw["jobs_complete"],artifacts_complete=raw["artifacts_complete"],
             jobs=jobs,artifacts=artifacts,receipt_sha256=sha(raw),reviewer=reviewer)
    runs=ops(db,True)["runs"];old=runs.get(run_id)
    if old:
        if any(old[k]!=rec[k] for k in ("source_id","job_id","plan_sha256")):raise ValueError("Run identity conflict")
        if old["receipt_sha256"]==rec["receipt_sha256"]:return dict(run_id=run_id,status="unchanged")
        if stamp(old["observed_at"])>=when:raise ValueError("Cannot replace with older/equal conflicting observation")
        # Never hide a previously observed artifact when a later listing is partial; retain explicit last observations.
        by_id={a["id"]:a for a in old["artifacts"]} if not rec["artifacts_complete"] else {}
        by_id.update({a["id"]:a for a in rec["artifacts"]});rec["artifacts"]=list(by_id.values())
    runs[run_id]=rec
    return dict(run_id=run_id,status="observed_metadata_only",jobs=len(jobs),artifacts=len(artifacts))
def exact_archived(r):
    h=r.get("proof",{}).get("video_sha256")
    return r.get("technical")=="passed" and r.get("editorial")=="approved" and r.get("storage")=="archive_recorded" and valid_sha(h) and r.get("archive",{}).get("video_sha256")==h
def clip_stage(c):
    rs=list(c["revisions"].values())
    if c.get("duplicate_of"):return "duplicate"
    if any(exact_archived(r) for r in rs):return "archived"
    if any(r.get("technical")=="passed" and r.get("editorial")=="approved" for r in rs):return "archive_needed"
    if any(r.get("technical")=="passed" and r.get("editorial")=="pending" for r in rs):return "editorial_review"
    if any(r.get("editorial")=="needs_revision" for r in rs):return "revision_needed"
    if rs and all(r.get("editorial")=="rejected" for r in rs):return "rejected"
    legacy=c.get("legacy_recovery",{})
    if legacy.get("file_qa_passed") is True:
        return "legacy_subtitles_need_review" if legacy.get("requires_subtitle_review") else "legacy_file_checked"
    if not rs:return "historical"
    return "qa_needed"
def source_summary(db,sid,eligible):
    src=db["sources"].get(sid);t=ops(db)["tasks"].get(task_id(sid));clips=[c for c in db["clips"].values() if c["source_id"]==sid]
    stages=Counter(clip_stage(c) for c in clips);cov=(src or {}).get("coverage") or {}
    plans=[(h,p) for h,p in db["plans"].items() if p["source_id"]==sid]
    missing=[]
    for h,p in plans:
        pending=[]
        for i,link in p["indices"].items():
            c=db["clips"][link["clip_id"]];r=c["revisions"][link["revision_id"]]
            # File-only recovery accounts for exactly the historical render, not its new repair revision.
            legacy=c.get("legacy_recovery",{})
            if (legacy.get("file_qa_passed") is True and legacy.get("saved_package")
                and legacy.get("original_plan_sha256")==h and legacy.get("original_index")==int(i)):
                continue
            # Exact revision evidence, distinct from source-level best revision readiness.
            if r.get("technical")!="passed" and clip_stage(c) not in ("duplicate","archived","rejected","archive_needed","editorial_review"):
                pending.append(int(i))
        if pending:missing.append(dict(plan_sha256=h,job_id=p["job_id"],indices=sorted(pending)))
    old_run=any(r.get("status")=="workflow_success_unverified_per_clip" for r in (src or {}).get("run_observations",[]))
    remote_runs=[r for r in ops(db)["runs"].values() if r["source_id"]==sid]
    recovered=any(r["conclusion"]=="success" and r["status"]=="completed" and r["artifacts"] for r in remote_runs)
    if active_runs(db,sid):action="reconcile_active_run"
    elif not src or not src.get("transcript_sha256"):action="prepare_or_recover_transcript"
    elif not cov.get("windows") or cov.get("reviewed")!=cov["windows"]:action="review_all_pending_windows"
    elif cov.get("visual_followups",0):action="review_visual_followups"
    elif stages["qa_needed"]:action="recover_existing_artifacts_or_qa" if old_run or recovered else "resolve_missing_qa"
    elif stages["legacy_subtitles_need_review"]:action="repair_recovered_subtitles"
    elif stages["revision_needed"]:action="review_revision_needed"
    elif stages["editorial_review"]:action="review_verified_clips"
    elif stages["archive_needed"]:action="archive_approved_clips"
    elif stages["legacy_file_checked"]:action="review_legacy_files_and_source_binding"
    elif stages["historical"]:action="resolve_historical_references"
    elif not clips:action="reviewed_no_new_clips"
    else:action="production_complete"
    return dict(source_id=sid,tag=(src or {}).get("tags",[(t or {}).get("source_tag")])[0],
        title=bounded((t or {}).get("title") or (src or {}).get("title"),180),
        identity=(src or {}).get("identity","local_hash_intake_not_uploaded"),
        duration_seconds=(src or {}).get("duration"),coverage=cov,spans=len(clips),stages=dict(stages),
        technical_pass=sum(any(r.get("technical")=="passed" for r in c["revisions"].values()) for c in clips),
        legacy_recovered=sum(c.get("legacy_recovery",{}).get("file_qa_passed") is True for c in clips),
        legacy_packaged=sum(bool(c.get("legacy_recovery",{}).get("saved_package")) for c in clips),
        legacy_subtitle_flags=sum(c.get("legacy_recovery",{}).get("requires_subtitle_review") is True for c in clips),
        approved=sum(any(r.get("technical")=="passed" and r.get("editorial")=="approved" for r in c["revisions"].values()) for c in clips),
        archived=sum(any(exact_archived(r) for r in c["revisions"].values()) for c in clips),
        published=sum(any(publication_history(r) for r in c["revisions"].values()) for c in clips),
        eligible=sum(c["clip_id"] in eligible for c in clips),next_action=action,pending_plan_indices=missing,task_status=(t or {}).get("status"))
def resources(db,as_of=None):
    at=as_of or clock();artifacts={};known=0.0;timed=0;untimed=0;incomplete=0;run_rows=[]
    for r in ops(db)["runs"].values():
        if not r["jobs_complete"]:incomplete+=1
        run_seconds=[]
        for j in r["jobs"]:
            if j["conclusion"]=="skipped":continue
            if j["started_at"] and j["completed_at"]:
                sec=(stamp(j["completed_at"])-stamp(j["started_at"])).total_seconds();run_seconds.append(sec);known+=sec;timed+=1
            else:untimed+=1
        for a in r["artifacts"]:
            old=artifacts.get(a["id"])
            observed=a.get("observed_at",r["observed_at"])
            if not old or stamp(observed)>stamp(old["observed_at"]):artifacts[a["id"]]=dict(a,run_id=r["run_id"],observed_at=observed)
        run_rows.append(dict(run_id=r["run_id"],job_id=r["job_id"],status=r["status"],conclusion=r["conclusion"],
                    observed_at=r["observed_at"],jobs=len(r["jobs"]),artifact_count=len(r["artifacts"]),
                    failed_jobs=sum(j["conclusion"] in ("failure","timed_out","startup_failure","cancelled","action_required") for j in r["jobs"]),
                    known_job_minutes=round(sum(run_seconds)/60,2) if run_seconds else None,
                    jobs_complete=r["jobs_complete"],artifacts_complete=r["artifacts_complete"]))
    expiry=[];usable=0;expired=0;unknown=0
    for a in artifacts.values():
        if a["expired"] or (a["expires_at"] and stamp(a["expires_at"])<=at):expired+=1;continue
        usable+=a["size_bytes"]
        if a["expires_at"]:
            days=(stamp(a["expires_at"])-at).total_seconds()/86400
            expiry.append(dict(id=a["id"],name=a["name"],run_id=a["run_id"],expires_at=a["expires_at"],days_remaining=round(days,1),size_bytes=a["size_bytes"]))
        else:unknown+=1
    expiry.sort(key=lambda a:a["expires_at"])
    return dict(runs=sorted(run_rows,key=lambda x:x["observed_at"],reverse=True),observed_artifacts=len(artifacts),
                nonexpired_observed_bytes=usable,expired_or_past_deadline=expired,unknown_expiry=unknown,
                expiry=expiry,expiring_7d=sum(0<=x["days_remaining"]<=7 for x in expiry),
                known_job_minutes=round(known/60,2) if timed else None,timed_jobs=timed,untimed_jobs=untimed,
                partial_job_lists=incomplete,note="Snapshot only; file availability and current run state need remote recheck. Job minutes are not billed minutes; lists may be partial.")
def report(db):
    p=policy();rows,_=candidate_rows(db,p,list(p["platforms"]));eligible={r["clip_id"]:r for r in rows}
    data=ops(db);sids=set(db["sources"])|{t["source_id"] for t in data["tasks"].values()}
    task_order={"active":0,"queued":1,"blocked":2,None:3,"complete":4,"cancelled":5}
    def order(sid):
        t=data["tasks"].get(task_id(sid),{})
        return (task_order[t.get("status")],-t.get("priority",0),t.get("created_at",""),sid)
    sources=[source_summary(db,s,eligible) for s in sorted(sids,key=order)]
    clips=[]
    for c in db["clips"].values():
        a=[r for r in c["revisions"].values() if r.get("technical")=="passed"]
        scores=[x["score"] for r in a if (x:=active_assessment(r,p))]
        clips.append(dict(clip_id=c["clip_id"],source_id=c["source_id"],title=c["title"],start=c["start"],end=c["end"],
            stage=clip_stage(c),technical_pass=bool(a),legacy_recovered=c.get("legacy_recovery",{}).get("file_qa_passed") is True,score=max(scores) if scores else None,eligible=c["clip_id"] in eligible,
            published=any(publication_history(r) for r in c["revisions"].values())))
    clips.sort(key=lambda c:(c["source_id"],c["start"]))
    q=sorted(({k:v for k,v in t.items() if k not in ("history","source_sha256")} for t in data["tasks"].values()),
             key=lambda t:(task_order[t["status"]],-t["priority"],t["created_at"]))
    summary=dict(sources=len(sources),spans=len(clips),technical_pass=sum(s["technical_pass"] for s in sources),
                 legacy_recovered=sum(s["legacy_recovered"] for s in sources),legacy_packaged=sum(s["legacy_packaged"] for s in sources),legacy_subtitle_flags=sum(s["legacy_subtitle_flags"] for s in sources),
                 approved=sum(s["approved"] for s in sources),archived=sum(s["archived"] for s in sources),eligible=len(rows),
                 published=sum(s["published"] for s in sources),queued=sum(t["status"]=="queued" for t in q),
                 active=sum(t["status"]=="active" for t in q))
    return dict(version=1,generated_at=now(),repository=db["repository"],summary=summary,stages=dict(Counter(c["stage"] for c in clips)),
                sources=sources,queue=q,resources=resources(db),learning=learning_status(db,learning_config()),clips=clips)
def brief(r,limit=8):
    return dict(generated_at=r["generated_at"],summary=r["summary"],stages=r["stages"],
        next_sources=[{k:v for k,v in s.items() if k not in ("pending_plan_indices",)} for s in r["sources"][:max(1,min(limit,30))]],
        resources={k:v for k,v in r["resources"].items() if k not in ("runs","expiry")},
        learning=r["learning"],note="Read the full report/dashboard for exact pending plan indices. No jobs or posts created.")
def estimate(clips,mb_per_clip,minutes_per_clip,batch_overhead=0,parallel=4,source_minutes=0,prepare_factor=0,rate=None,storage_rate=None):
    if type(clips) is not int or not 0<=clips<=2560 or type(parallel) is not int or not 1<=parallel<=4:raise ValueError("Clips 0–2560, parallel 1–4")
    for n in (mb_per_clip,minutes_per_clip,batch_overhead,source_minutes,prepare_factor):nonneg(n,10**6)
    if rate is not None:nonneg(rate,10**6)
    if storage_rate is not None:nonneg(storage_rate,10**6)
    counts=[min(10,clips-i) for i in range(0,clips,10)]
    batch_minutes=[n*minutes_per_clip+batch_overhead for n in counts]
    prepare=source_minutes*prepare_factor;runner=prepare+sum(batch_minutes)
    wall=prepare+sum(max(batch_minutes[i:i+parallel]) for i in range(0,len(batch_minutes),parallel))
    gb=clips*mb_per_clip/1000
    return dict(status="scenario_not_measured",clips=clips,batches=len(counts),parallel=parallel,
         assumed_mb_per_clip=mb_per_clip,assumed_runner_minutes_per_clip=minutes_per_clip,assumed_batch_overhead_minutes=batch_overhead,
         assumed_source_minutes=source_minutes,assumed_prepare_factor=prepare_factor,assumed_rate_per_minute=rate,assumed_storage_rate_per_gb_month=storage_rate,runner_minutes=round(runner,2),
         approximate_wall_minutes=round(wall,2),output_gb_decimal=round(gb,3),
         compute_cost_scenario=round(runner*rate,4) if rate is not None else None,
         storage_cost_per_month_scenario=round(gb*storage_rate,4) if storage_rate is not None else None,
         note="User-supplied assumptions/rates, not measured billing or official prices; excludes queue wait, downloads, retries, rounding and retention charges.")
def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--db",default=str(DEFAULT));sub=p.add_subparsers(dest="cmd",required=True)
    x=sub.add_parser("enqueue");x.add_argument("--tag",required=True);x.add_argument("--title",default="");x.add_argument("--priority",type=int,default=50);x.add_argument("--file")
    x=sub.add_parser("claim");x.add_argument("--worker",required=True)
    for action in ("release","block","finish","requeue","cancel"):
        x=sub.add_parser(action);x.add_argument("task");x.add_argument("--worker",required=True);x.add_argument("--reason",required=True);x.add_argument("--confirmed-idle",action="store_true")
    x=sub.add_parser("observe-run");x.add_argument("receipt");x.add_argument("--reviewer",required=True);x.add_argument("--confirmed-remote",action="store_true");x.add_argument("--job-file")
    x=sub.add_parser("brief");x.add_argument("--limit",type=int,default=8)
    x=sub.add_parser("report");x.add_argument("--out",required=True)
    x=sub.add_parser("dashboard");x.add_argument("--out",required=True)
    x=sub.add_parser("estimate");x.add_argument("--clips",type=int,required=True);x.add_argument("--mb-per-clip",type=float,required=True);x.add_argument("--minutes-per-clip",type=float,required=True);x.add_argument("--batch-overhead",type=float,default=0);x.add_argument("--parallel",type=int,default=4);x.add_argument("--source-minutes",type=float,default=0);x.add_argument("--prepare-factor",type=float,default=0);x.add_argument("--rate",type=float);x.add_argument("--storage-rate",type=float)
    a=p.parse_args()
    if a.cmd=="estimate":r=estimate(a.clips,a.mb_per_clip,a.minutes_per_clip,a.batch_overhead,a.parallel,a.source_minutes,a.prepare_factor,a.rate,a.storage_rate)
    elif a.cmd in ("brief","report","dashboard"):
        d=report(load(a.db));r=brief(d,getattr(a,"limit",8))
        if a.cmd=="report":save(a.out,d)
        if a.cmd=="dashboard":
            from dashboard import render
            path=Path(a.out);path.parent.mkdir(parents=True,exist_ok=True);path.write_text(render(d),encoding="utf-8")
    else:
        with transaction(a.db) as db:
            if a.cmd=="enqueue":r=enqueue(db,a.tag,a.title,a.priority,a.file)
            elif a.cmd=="claim":r=claim(db,a.worker)
            elif a.cmd=="observe-run":r=run_receipt(db,read(a.receipt),a.reviewer,a.confirmed_remote,job=read(a.job_file) if a.job_file else None)
            else:r=change(db,a.task,a.cmd,a.worker,a.reason,a.confirmed_idle)
    print(json.dumps(r,ensure_ascii=False,separators=(",",":")))
if __name__=="__main__":main()
