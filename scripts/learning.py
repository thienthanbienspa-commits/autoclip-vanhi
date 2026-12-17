#!/usr/bin/env python3
"""V2.5: verified post snapshot imports and sample-gated, advisory content learning."""
from __future__ import annotations
import argparse
import datetime as dt
import math
import re
import statistics
from collections import defaultdict
from pathlib import Path
from zoneinfo import ZoneInfo
from catalog import DEFAULT as DB_DEFAULT, load, save, transaction, read, sha, now, bounded
from source_identity import valid_sha

DEFAULT = Path(__file__).resolve().parent.parent / "config/learning.json"
PLATFORMS = ("youtube", "facebook", "tiktok", "instagram", "other")
TRAFFIC = ("organic", "all", "paid")
COUNT_FIELDS = ("views", "likes", "comments", "shares", "followers_attributed")
DECIMAL_FIELDS = ("avg_view_seconds", "completion_pct")
METRICS = ("views", "average_watch_pct", "completion_pct", "followers_per_1000_views",
           "shares_per_1000_views", "interactions_per_1000_views")
DIMS = ("topic", "hook", "title_length", "duration", "local_hour")
TOKEN = re.compile(r"[A-Za-z0-9._:-]{1,80}")
MAX_ROWS = 1000

def current():
    return dt.datetime.now(dt.timezone.utc)

def timestamp(value):
    if not isinstance(value, str):
        raise ValueError("Timestamp must be ISO-8601 with timezone")
    t = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    if t.tzinfo is None:
        raise ValueError("Timestamp requires timezone")
    return t.astimezone(dt.timezone.utc)

def config(path=DEFAULT):
    p = read(path)
    if (p.get("version") != 1 or set(p["metrics"]) != set(METRICS)
            or p["windows_days"] != [7, 28] or not 0 < p["tolerance_hours"] <= 24
            or not 2 <= p["minimum_group_posts"] <= 100
            or p["minimum_cohort_posts"] < 2*p["minimum_group_posts"]
            or p["minimum_views_for_rates"] < 1 or not 28 <= p["lookback_days"] <= 365):
        raise ValueError("Invalid learning policy")
    for v in p["metrics"].values():
        if any(type(v[k]) not in (float, int) or not math.isfinite(v[k]) or v[k] < 0
               for k in ("minimum_absolute_lift", "minimum_relative_lift")):
            raise ValueError("Invalid lift threshold")
    ZoneInfo(p["timezone"])
    return p

def key(platform, post_id):
    return "post-" + sha([platform, post_id])[:32]

def publications(db):
    """Bind post ID to the exact proof, including publications retained after a re-render."""
    result = {}
    for clip_id, clip in db["clips"].items():
        for revision_id, revision in clip["revisions"].items():
            sources = [(revision.get("proof", {}), revision.get("published", []))]
            sources.extend((x.get("proof") or {}, x.get("published", []))
                           for x in revision.get("previous_proofs", []))
            for proof, posts in sources:
                for post in posts:
                    uid = key(post["platform"], post["post_id"])
                    if uid in result:
                        raise ValueError("Ambiguous publication identity in catalog")
                    h = post.get("video_sha256")
                    exact = valid_sha(h) and h == proof.get("video_sha256")
                    seconds = proof.get("seconds") if exact else None
                    if (type(seconds) not in (int, float) or not math.isfinite(seconds)
                            or not 0 < seconds <= 600):
                        seconds = None
                    result[uid] = dict(clip_id=clip_id, revision_id=revision_id,
                        platform=post["platform"], post_id=post["post_id"],
                        published_at=timestamp(post["published_at"]).isoformat(),
                        video_sha256=h, exact_proof=exact, duration_seconds=seconds)
    return result

def unchanged_binding(a,b):
    return all(a.get(k) == b.get(k) for k in
               ("clip_id","revision_id","platform","post_id","published_at","video_sha256","duration_seconds"))

def checked_alias(value, label):
    if not isinstance(value, str) or not TOKEN.fullmatch(value):
        raise ValueError(label+" must be a short non-secret alias")
    return value

def normalized_metrics(raw):
    if not isinstance(raw, dict) or "views" not in raw or set(raw) - set(COUNT_FIELDS+DECIMAL_FIELDS):
        raise ValueError("Metrics need views; unexpected fields are forbidden")
    result = {}
    for k,v in raw.items():
        if v is None:
            continue
        if k in COUNT_FIELDS:
            if type(v) is not int or not 0 <= v <= 10**12:
                raise ValueError("Invalid nonnegative integer "+k)
        else:
            if type(v) not in (float,int) or not math.isfinite(v) or not 0 <= v <= (100 if k=="completion_pct" else 86400):
                raise ValueError("Invalid numeric "+k)
        result[k]=v
    if "views" not in result:
        raise ValueError("Missing views, not zero")
    if result["views"]==0 and any(result.get(k,0)>0 for k in DECIMAL_FIELDS+COUNT_FIELDS[1:]):
        raise ValueError("Positive interaction/watch data with zero views; verify metric definitions")
    return result

def normalize_context(raw,p):
    if not isinstance(raw,dict) or set(raw)-{"topic","hook","title_chars"}:
        raise ValueError("Context only accepts verified topic, hook, title_chars")
    out={}
    for k,v in raw.items():
        if v is None:
            continue
        if k=="topic" and v not in p["topic_ids"]:raise ValueError("Unknown topic")
        if k=="hook" and v not in p["hook_types"]:raise ValueError("Unknown hook type")
        if k=="title_chars" and (type(v) is not int or not 0<=v<=10000):raise ValueError("Invalid actual title length")
        out[k]=v
    return out

def ingest(db,source,p,source_hash,reviewer,confirmed=False,replace_reason=None,as_of=None):
    """Validate entire input before mutating catalog. Source hash is provenance, not platform signature."""
    import copy
    clock=as_of or current()
    if not confirmed or not bounded(reviewer,80) or not valid_sha(source_hash):
        raise ValueError("Confirm real authorized source and reviewer")
    if not isinstance(source,dict) or set(source)!={"version","rows"} or source["version"]!=1:
        raise ValueError("Expected V2.5 normalized snapshot JSON")
    rows=source["rows"]
    if not isinstance(rows,list) or not 1<=len(rows)<=MAX_ROWS:
        raise ValueError("Expected 1–1000 metric rows")
    if replace_reason is not None and (not bounded(replace_reason,240) or len(rows)!=1):
        raise ValueError("A correction needs a specific reason and exactly one row")
    posts=publications(db)
    perf=copy.deepcopy(db.get("performance",{"version":1,"posts":{}}))
    if perf.get("version")!=1:raise ValueError("Unknown performance schema")
    stored=perf["posts"];added=unchanged=corrected=enriched=0;seen=set()
    base_fields={"platform","post_id","account","metric_set","traffic","observed_at","window_days","metrics"}
    for row in rows:
        if not isinstance(row,dict) or not base_fields<=set(row) or set(row)-base_fields-{"context"}:
            raise ValueError("Invalid snapshot row fields")
        platform=row["platform"];post_id=row["post_id"]
        if platform not in PLATFORMS or not isinstance(post_id,str) or not re.fullmatch(r"[A-Za-z0-9._:-]{1,180}",post_id):
            raise ValueError("Invalid platform or post ID")
        uid=key(platform,post_id);pub=posts.get(uid)
        if not pub or not pub["exact_proof"]:
            raise ValueError("Post is not recorded with exact QA publication proof")
        account=checked_alias(row["account"],"Account")
        metric_set=checked_alias(row["metric_set"],"Metric set")
        traffic=row["traffic"]
        if traffic not in TRAFFIC:raise ValueError("Specify organic, all or paid traffic")
        window=row["window_days"]
        if type(window) is not int or window not in p["windows_days"]:raise ValueError("Unsupported observation window")
        t=timestamp(row["observed_at"]);pub_time=timestamp(pub["published_at"])
        target=pub_time+dt.timedelta(days=window)
        if t>clock or t<pub_time or abs((t-target).total_seconds())>p["tolerance_hours"]*3600:
            raise ValueError("Observation not within target age window, or in future")
        if (uid,window) in seen:raise ValueError("Duplicate post/window within import")
        seen.add((uid,window))
        metrics=normalized_metrics(row["metrics"]);ctx=normalize_context(row.get("context",{}),p)
        item=stored.get(uid)
        if item is None:
            item=dict(binding={k:v for k,v in pub.items() if k!="exact_proof"},account=account,
                      context={},snapshots={});stored[uid]=item
        if not unchanged_binding(item["binding"],pub) or item["account"]!=account:
            raise ValueError("Publication proof or account changed; reconcile before import")
        before_context=dict(item["context"])
        for k,v in ctx.items():
            if k in item["context"] and item["context"][k]!=v:raise ValueError("Conflicting verified context; reconcile before import")
            item["context"][k]=v
        if before_context!=item["context"]:enriched+=1
        # Keep one comparable snapshot per post/window. Changing data needs explicit correction.
        payload=dict(observed_at=t.isoformat(),metric_set=metric_set,traffic=traffic,metrics=metrics)
        old=item["snapshots"].get(str(window))
        if old and old["payload"]==payload:
            unchanged+=1;continue
        if old and replace_reason is None:raise ValueError("Conflicting observation: explicit single-row correction required")
        snap=dict(payload=payload,source_sha256=source_hash,reviewer=bounded(reviewer,80),imported_at=now())
        if old:
            snap["corrections"]=old.get("corrections",[])+[dict(previous_payload_sha256=sha(old["payload"]),
                previous_source_sha256=old["source_sha256"],reason=bounded(replace_reason,240),corrected_at=now())]
            corrected+=1
        else:
            if replace_reason is not None:raise ValueError("No existing snapshot to correct")
            added+=1
        item["snapshots"][str(window)]=snap
    db["performance"]=perf
    return dict(added=added,unchanged=unchanged,corrected=corrected,context_enriched=enriched,
                note="Reviewer-attested normalized source; no platform API authentication.")

def status(db,p,as_of=None):
    posts=publications(db);perf=db.get("performance",{}).get("posts",{})
    clock=as_of or current();coverage={}
    for window in p["windows_days"]:
        c=dict(recorded=0,due=0,not_due=0,missed=0,unbound=0,stale_binding=0)
        for uid,pub in posts.items():
            item=perf.get(uid)
            if not pub["exact_proof"]:c["unbound"]+=1;continue
            if item and not unchanged_binding(item["binding"],pub):c["stale_binding"]+=1;continue
            if item and unchanged_binding(item["binding"],pub) and str(window) in item["snapshots"]:
                c["recorded"]+=1;continue
            target=timestamp(pub["published_at"])+dt.timedelta(days=window)
            delta=(clock-target).total_seconds()/3600
            c["not_due" if delta < -p["tolerance_hours"] else "missed" if delta > p["tolerance_hours"] else "due"]+=1
        coverage[str(window)]=c
    return dict(publications=len(posts),tracked_posts=len(perf),windows=coverage,
                note="Missing observations remain missing; late lifetime totals cannot substitute.")

def due(db,p,window,limit=30,as_of=None):
    clock=as_of or current();rows=[];perf=db.get("performance",{}).get("posts",{})
    if window not in p["windows_days"]:raise ValueError("Unsupported window")
    for uid,pub in publications(db).items():
        item=perf.get(uid)
        if not pub["exact_proof"] or (item and (not unchanged_binding(item["binding"],pub) or str(window) in item["snapshots"])):continue
        target=timestamp(pub["published_at"])+dt.timedelta(days=window)
        tolerance=dt.timedelta(hours=p["tolerance_hours"])
        if target-tolerance<=clock<=target+tolerance:
            rows.append(dict(platform=pub["platform"],post_id=pub["post_id"],clip_id=pub["clip_id"],
                            target_utc=target.isoformat(),deadline_utc=(target+tolerance).isoformat()))
    rows.sort(key=lambda x:x["deadline_utc"])
    return dict(window_days=window,due=len(rows),rows=rows[:max(1,min(limit,100))])

def capture_template(db,p,window,limit=100,as_of=None):
    """Create a deliberately unfilled input for due posts; never invent metrics."""
    pending=due(db,p,window,limit,as_of)
    stored=db.get("performance",{}).get("posts",{})
    rows=[]
    for record in pending["rows"]:
        item=stored.get(key(record["platform"],record["post_id"]),{})
        rows.append(dict(platform=record["platform"],post_id=record["post_id"],
                    account=item.get("account"),metric_set=None,traffic=None,
                    observed_at=None,window_days=window,context=item.get("context",{}),
                    metrics={k:None for k in COUNT_FIELDS+DECIMAL_FIELDS}))
    return dict(version=1,rows=rows)

def features(pub,ctx,p):
    length=ctx.get("title_chars");seconds=pub["duration_seconds"]
    return dict(topic=ctx.get("topic"),hook=ctx.get("hook"),
        title_length=None if length is None else "0-40" if length<=40 else "41-70" if length<=70 else "71+",
        duration=None if seconds is None else "≤30s" if seconds<=30 else "31-60s" if seconds<=60 else "61-90s" if seconds<=90 else ">90s",
        local_hour=timestamp(pub["published_at"]).astimezone(ZoneInfo(p["timezone"])).strftime("%H:00"))

def metric_values(m,seconds,p):
    views=m["views"];values={"views":views}
    if views<p["minimum_views_for_rates"]:return values
    if seconds and "avg_view_seconds" in m:values["average_watch_pct"]=100*m["avg_view_seconds"]/seconds
    if "completion_pct" in m:values["completion_pct"]=m["completion_pct"]
    for raw,name in [("followers_attributed","followers_per_1000_views"),("shares","shares_per_1000_views")]:
        if raw in m:values[name]=1000*m[raw]/views
    if all(k in m for k in ("likes","comments","shares")):
        values["interactions_per_1000_views"]=1000*sum(m[k] for k in ("likes","comments","shares"))/views
    return values

def canonical(db,cid):
    seen=set()
    while cid not in seen:
        seen.add(cid);other=db["clips"].get(cid,{}).get("duplicate_of")
        if not other:return cid
        cid=other
    raise ValueError("Invalid duplicate cycle")

def analyze(db,p,window=7,platform=None,as_of=None):
    clock=as_of or current()
    if window not in p["windows_days"] or (platform is not None and platform not in PLATFORMS):
        raise ValueError("Unsupported report filter")
    groups=defaultdict(list);posts=publications(db);excluded=defaultdict(int)
    perf=db.get("performance",{}).get("posts",{})
    for uid,item in perf.items():
        pub=posts.get(uid);snap=item["snapshots"].get(str(window))
        if not snap:continue
        if not pub or not pub["exact_proof"] or not unchanged_binding(pub,item["binding"]):
            excluded["stale_binding"]+=1;continue
        if platform and pub["platform"]!=platform:continue
        data=snap["payload"];observed=timestamp(data["observed_at"])
        if observed>clock or observed<clock-dt.timedelta(days=p["lookback_days"]):
            excluded["outside_lookback"]+=1;continue
        if abs((observed-(timestamp(pub["published_at"])+dt.timedelta(days=window))).total_seconds())>p["tolerance_hours"]*3600:
            excluded["outside_age_window"]+=1;continue
        scope=(pub["platform"],item["account"],data["metric_set"],data["traffic"])
        groups[scope].append(dict(clip=canonical(db,pub["clip_id"]),posted=pub["published_at"],key=uid,
                          features=features(pub,item["context"],p),
                          values=metric_values(data["metrics"],pub["duration_seconds"],p)))
    cohorts=[];hints=[]
    for scope,rows in sorted(groups.items()):
        # One canonical idea per cohort/window; retain the earliest included actual publication, never the highest performing.
        unique={}
        for row in sorted(rows,key=lambda x:(x["posted"],x["key"])):
            unique.setdefault(row["clip"],row)
        excluded["reposted_idea"]+=len(rows)-len(unique)
        rows=list(unique.values());label=dict(zip(("platform","account","metric_set","traffic"),scope))
        summaries={}
        if len(rows)<p["minimum_cohort_posts"]:stage="insufficient_sample"
        else:stage="sample_ready"
        for metric in METRICS:
            sampled=[r for r in rows if metric in r["values"]]
            vals=[r["values"][metric] for r in sampled]
            summaries[metric]=dict(n=len(vals),median=round(statistics.median(vals),3) if vals else None)
            if len(vals)<p["minimum_cohort_posts"]:continue
            for dim in DIMS:
                known=[r for r in sampled if r["features"][dim] is not None]
                if len(known)<p["minimum_cohort_posts"]:continue
                for value in sorted({r["features"][dim] for r in known}):
                    arm=[r["values"][metric] for r in known if r["features"][dim]==value]
                    rest=[r["values"][metric] for r in known if r["features"][dim]!=value]
                    if min(len(arm),len(rest))<p["minimum_group_posts"]:continue
                    a,b=statistics.median(arm),statistics.median(rest);lift=a-b
                    cut=p["metrics"][metric]
                    if lift<max(cut["minimum_absolute_lift"],abs(b)*cut["minimum_relative_lift"]) or lift<=0:continue
                    hints.append(dict(scope=label,dimension=dim,value=value,metric=metric,n_group=len(arm),
                        n_other=len(rest),group_median=round(a,3),other_median=round(b,3),absolute_lift=round(lift,3),
                        status="hypothesis_needs_prospective_test"))
        cohorts.append(dict(scope=label,n=len(rows),stage=stage,metrics=summaries))
    # Prefer follower conversion and retention, then shares/interactions/reach; never compare raw units across metrics.
    priorities={m:i for i,m in enumerate(("followers_per_1000_views","average_watch_pct","completion_pct","shares_per_1000_views","interactions_per_1000_views","views"))}
    hints.sort(key=lambda h:(priorities[h["metric"]],-min(h["n_group"],h["n_other"]),-h["absolute_lift"],str(h["scope"]),h["dimension"],h["value"]))
    return dict(version=1,window_days=window,policy_sha256=sha(p),lookback_days=p["lookback_days"],
                status="hypotheses_available" if hints else "no_supported_hypothesis" if cohorts else "cold_start",
                cohorts=cohorts,hypotheses=hints,excluded=dict(excluded),
                note="Observational medians, not causality or virality; rates use views only within matching definition. Test one variable prospectively. Never change editorial eligibility or posting schedule automatically.")

def brief(report,limit=8):
    return dict(window_days=report["window_days"],status=report["status"],cohorts=len(report["cohorts"]),
                compared_posts=sum(c["n"] for c in report["cohorts"]),
                hypotheses_total=len(report["hypotheses"]),top=report["hypotheses"][:max(1,min(limit,20))],
                excluded=report["excluded"],note=report["note"])

def main():
    import json
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--db",default=str(DB_DEFAULT));p.add_argument("--policy",default=str(DEFAULT))
    sub=p.add_subparsers(dest="cmd",required=True)
    sub.add_parser("status")
    x=sub.add_parser("due");x.add_argument("--window",type=int,default=7);x.add_argument("--limit",type=int,default=30)
    x=sub.add_parser("capture-template");x.add_argument("--window",type=int,default=7);x.add_argument("--limit",type=int,default=100);x.add_argument("--out",required=True)
    x=sub.add_parser("ingest");x.add_argument("source");x.add_argument("--reviewer",required=True);x.add_argument("--confirmed-source",action="store_true");x.add_argument("--replace-reason")
    for name in ("report","brief"):
        x=sub.add_parser(name);x.add_argument("--window",type=int,default=7);x.add_argument("--platform",choices=PLATFORMS);x.add_argument("--limit",type=int,default=8)
        if name=="report":x.add_argument("--out",required=True)
    a=p.parse_args();cfg=config(a.policy)
    if a.cmd=="ingest":
        # Parse and hash the same bytes, avoiding a time-of-check/time-of-use mismatch.
        import hashlib
        raw=Path(a.source).read_bytes()
        if len(raw)>10_000_000:raise ValueError("Normalized input too large")
        source=json.loads(raw.decode("utf-8-sig"))
        with transaction(a.db) as db:result=ingest(db,source,cfg,hashlib.sha256(raw).hexdigest(),a.reviewer,a.confirmed_source,a.replace_reason)
    else:
        db=load(a.db)
        if a.cmd=="status":result=status(db,cfg)
        elif a.cmd=="due":result=due(db,cfg,a.window,a.limit)
        elif a.cmd=="capture-template":
            template=capture_template(db,cfg,a.window,a.limit);save(a.out,template)
            result=dict(window_days=a.window,rows=len(template["rows"]),note="Fill only observed values from authorized source. Nulls are deliberately uncollected.")
        else:
            report=analyze(db,cfg,a.window,a.platform)
            if a.cmd=="report":save(a.out,report)
            result=brief(report,a.limit)
    print(json.dumps(result,ensure_ascii=False,separators=(",",":")))

if __name__=="__main__":main()
