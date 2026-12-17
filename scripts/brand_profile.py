"""Project identity and branding. No secret, cross-repo credential, or media is shared."""
from __future__ import annotations
import argparse,hashlib,json,os,re
from pathlib import Path
ROOT=Path(__file__).resolve().parent.parent
BRAND=ROOT/'config/brand.json'
LEGACY=ROOT/'config/legacy-brand.json'
COLORS=('top','bottom','accent','highlight','text','muted','panel','line')
REPO=re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,99}/[A-Za-z0-9][A-Za-z0-9_.-]{0,99}')
SITE=re.compile(r'https://[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?(?::443)?(?:/[A-Za-z0-9._~/-]*)?')
KEYS={'version','project_id','repository','enabled','name','website','speaker','series','cta_heading','cta_detail','cta_label','hashtags','palette'}
def digest(p):return hashlib.sha256(json.dumps(p,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()
def read_profile(path):
    p=json.loads(Path(path).read_text(encoding='utf-8'))
    if set(p)!=KEYS or p.get('version')!=1 or type(p.get('enabled')) is not bool:raise ValueError('Invalid brand profile schema')
    if not re.fullmatch(r'[a-z][a-z0-9-]{1,39}',p['project_id']) or not REPO.fullmatch(p['repository']):raise ValueError('Invalid project identity')
    for k,limit in [('name',48),('speaker',60),('series',70),('cta_heading',20),('cta_detail',65),('cta_label',32)]:
        v=p[k]
        if not isinstance(v,str) or not v.strip() or len(v)>limit or any(ord(c)<32 for c in v):raise ValueError('Invalid brand field: '+k)
    if not isinstance(p['website'],str) or (p['website'] and not SITE.fullmatch(p['website'])) or len(p['website'])>79:raise ValueError('Website must be an HTTPS site without credentials, query or fragment')
    if p['enabled'] and not p['website']:raise ValueError('Enabled project requires confirmed website')
    if not isinstance(p['hashtags'],list) or len(p['hashtags'])>8 or not all(isinstance(t,str) and re.fullmatch(r'#[\w]{1,40}',t) for t in p['hashtags']):raise ValueError('Invalid brand hashtags')
    if not isinstance(p['palette'],dict) or set(p['palette'])!=set(COLORS) or not all(isinstance(v,str) and re.fullmatch(r'#[0-9A-Fa-f]{6}',v) for v in p['palette'].values()):raise ValueError('Invalid palette')
    def luminance(c):
        a=[int(c[i:i+2],16)/255 for i in (1,3,5)]
        return sum(w*(x/12.92 if x<=.04045 else ((x+.055)/1.055)**2.4) for w,x in zip((.2126,.7152,.0722),a))
    for fg in ('text','highlight','muted'):
        for bg in ('top','bottom','panel'):
            a,b=sorted((luminance(p['palette'][fg]),luminance(p['palette'][bg])))
            if (b+.05)/(a+.05)<4.5:raise ValueError('Insufficient contrast: '+fg+'/'+bg)
    return p
def configured():
    if BRAND.is_file():
        p=read_profile(BRAND)
        repo=os.environ.get('GITHUB_REPOSITORY')
        if repo and repo.casefold()!=p['repository'].casefold():raise ValueError('Profile belongs to another repository')
        return p
    if os.environ.get('AUTOCLIP_PROJECT_REQUIRED')=='1':raise ValueError('Missing project-owned config/brand.json')
    return None
def legacy():
    if not LEGACY.is_file():raise ValueError('Missing project profile')
    return read_profile(LEGACY)
def active():
    p=configured()
    if p is None:return legacy()
    if not p['enabled']:raise ValueError('Project disabled: confirm brand identity and website first')
    return p
def repository():
    p=configured()
    return (p or legacy())['repository']
def bind_job(job):
    p=configured()
    if p is None:return job
    p=active()
    for k,v in {'project_id':p['project_id'],'brand_sha256':digest(p),'project_repository':p['repository']}.items():
        if k in job and job[k]!=v:raise ValueError('Job belongs to a different project/profile')
        job[k]=v
    return job
def clip_brand(p):return dict(brand=p['website'].removeprefix('https://'),speaker=p['speaker'],series=p['series'])
def validate_clip(c,p):
    for k,v in clip_brand(p).items():
        if k in c and c[k]!=v:raise ValueError('Clip attempts to override project brand: '+k)
    if c.get('style','pro')!='pro' or c.get('layout','full') not in ('screen','full'):raise ValueError('Project requires Pro screen/full layout')
def validate_job(job):
    p=configured()
    if p is None:return
    p=active()
    for k,v in {'project_id':p['project_id'],'brand_sha256':digest(p),'project_repository':p['repository']}.items():
        if job.get(k)!=v:raise ValueError('Missing or stale job identity: '+k)
    if job.get('operation') in ('cut','scan_cut'):
        if job.get('aspect','vertical')!='vertical' or job.get('refresh_subtitles') is not True or job.get('subtitle_model','medium')!='medium':raise ValueError('Project cut requires vertical HQ and fresh ASR')
        for c in job.get('clips',[]):validate_clip(c,p)
def require_repo(repo):
    p=configured()
    if p and p['repository'].lower()!=repo.lower():raise ValueError('Cross-project source/catalog rejected')
def main():
    a=argparse.ArgumentParser(description=__doc__);s=a.add_subparsers(dest='command',required=True)
    s.add_parser('status');b=s.add_parser('bind');b.add_argument('input');b.add_argument('output');v=s.add_parser('validate');v.add_argument('job')
    o=a.parse_args()
    if o.command=='status':
        p=configured() or legacy();print(json.dumps({'project':p['project_id'],'repository':p['repository'],'enabled':p['enabled'],'brand_sha256':digest(p)},ensure_ascii=False))
    else:
        j=json.loads(Path(o.input if o.command=='bind' else o.job).read_text())
        if o.command=='bind':
            bind_job(j);validate_job(j);Path(o.output).write_text(json.dumps(j,ensure_ascii=False,indent=2)+'\n')
        else:validate_job(j);print('Project job validated')
if __name__=='__main__':main()
