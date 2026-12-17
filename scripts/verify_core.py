"""Verify the pinned engine snapshot before running any project job."""
import argparse,base64,hashlib,json,re
from pathlib import Path
ROOT=Path(__file__).resolve().parent.parent
def sha(b):return hashlib.sha256(b).hexdigest()
def verify(root=ROOT,fonts=True):
    root=Path(root);lock=json.loads((root/'core.lock.json').read_text())
    if lock.get('version')!=1 or lock.get('engine_version')!='2.7' or not re.fullmatch(r'[0-9a-f]{40}',lock.get('core_commit','')):raise ValueError('Invalid core lock')
    for name,digest in lock['files'].items():
        p=root/name
        if not p.is_file() or p.is_symlink() or not p.resolve().is_relative_to(root.resolve()) or sha(p.read_bytes())!=digest:raise ValueError('Core file mismatch: '+name)
    if fonts:
        for name,digest in lock['fonts'].items():
            if not re.fullmatch(r'BeVietnamPro-(Regular|Bold)\.ttf',name):raise ValueError('Invalid font asset')
            raw=base64.b64decode((root/'assets/fonts'/f'{name}.b64').read_text().strip(),validate=True)
            if sha(raw)!=digest:raise ValueError('Font hash mismatch')
            p=root/'assets/fonts'/name
            if p.is_symlink():raise ValueError('Symlink font refused')
            p.write_bytes(raw)
    print('Core V'+lock['engine_version']+' '+lock['core_commit'][:12]+' verified')
if __name__=='__main__':verify()
