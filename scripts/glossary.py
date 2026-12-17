"""Brand vocabulary for ASR prompt + non-destructive caption review hints."""
import json
import re
from pathlib import Path

DEFAULT=Path(__file__).resolve().parent.parent/'config/glossary.json'
def load_glossary(path=DEFAULT):
    g=json.loads(Path(path).read_text(encoding='utf-8'))
    terms=g.get('terms')
    if not isinstance(terms,list) or not all(isinstance(x,str) and 0<len(x)<=80 and '\n' not in x for x in terms) or len(terms)>100:
        raise ValueError('Invalid glossary terms')
    return g

def prompt(language='vi',path=DEFAULT):
    return ', '.join(load_glossary(path)['terms'])[:1200]+'.' if language in ('vi','en') else None

def review(srt,output,path=DEFAULT):
    g=load_glossary(path);findings=[]
    for block in re.split(r'\n\s*\n',Path(srt).read_text(encoding='utf-8-sig').strip()):
        lines=block.splitlines()
        if len(lines)<3 or '-->' not in lines[1]:continue
        text=' '.join(lines[2:]);hints=[]
        for e in g.get('review_variants',[]):
            for variant in e['variants']:
                m=re.search(r'(?<!\w)'+re.escape(variant)+r'(?!\w)',text,re.I)
                if m and m.group()!=e['suggestion']:
                    hints.append({'heard':m.group(),'suggestion':e['suggestion']});break
        if hints:findings.append({'cue':lines[0],'time':lines[1],'hints':hints})
    result={'version':g['version'],'review_required':True,'automatic_replacements':False,'findings':findings}
    Path(output).write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    return result
