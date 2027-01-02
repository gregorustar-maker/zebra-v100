#!/usr/bin/env python3
"""Build both names of the same offline source distribution on macOS/Linux."""
import gzip
import hashlib
import os
import re
import shutil
import tarfile
import tempfile
from pathlib import Path
import runpy

ROOT = Path(__file__).resolve().parents[1]
stage = runpy.run_path(str(ROOT/'packaging/stage.py'))['stage']

NAME='zebra-v100-1.2.0'
DIST=ROOT/'dist'


def archive(src, target):
    approved = {}
    for line in (src/'packaging/open-inputs.sha256').read_text().splitlines():
        digest, name = line.split('  ')
        approved[name] = digest
    for name in ('docs/HOW_IT_WORKS.md','docs/CLEAN_INSTALL_GUIDE.md','packaging/verify-clean-install.sh',
                 'packaging/zebra_inspector.py','packaging/zebra-v100-inspector.desktop',
                 'packaging/zebra_doctor.py','packaging/zmap_tools.py','zebra-v100-inspector'):
        if not (src/name).is_file():
            raise FileNotFoundError(name)
    with target.open('wb') as f, gzip.GzipFile(filename='',fileobj=f,mode='wb',mtime=0,compresslevel=7) as g, \
         tarfile.open(fileobj=g,mode='w',format=tarfile.PAX_FORMAT) as tar:
        for p in [src]+sorted(src.rglob('*')):
            info=tar.gettarinfo(str(p),arcname=str(p.relative_to(src.parent)))
            info.uid=info.gid=info.mtime=0
            info.uname=info.gname='root'
            if info.isreg():
                name = p.relative_to(src).as_posix()
                data = p.read_bytes()
                if name in approved:
                    if hashlib.sha256(data).hexdigest() != approved.pop(name):
                        raise ValueError('changed binary input: '+name)
                elif b'\0' in data or p.suffix.lower() in ('.bin','.rom','.so','.cubin','.ptx','.run','.fw'):
                    raise ValueError('unapproved binary input: '+name)
                else:
                    data.decode('utf-8')
                # Never store a denylist of real OBD identifiers in the release.
                if re.search(rb'(?<![0-9])032(?!0000000001)[0-9]{10}(?![0-9])|(?<![0-9])(?:192[.]168|100[.][0-9]{1,3})[.][0-9]{1,3}[.][0-9]{1,3}(?![0-9])', name.encode()+b'\n'+data):
                    raise ValueError('possible hardware or network identifier: '+name)
                info.mode=0o755 if info.mode&0o111 else 0o644
                with p.open('rb') as stream:
                    tar.addfile(info,stream)
            elif info.isdir() or info.issym():
                if info.issym():
                    assert not os.path.isabs(info.linkname) and '..' not in Path(info.linkname).parts
                    assert p.resolve().is_file()
                info.mode=0o777 if info.issym() else 0o755
                tar.addfile(info)
            else:
                raise ValueError(f'unexpected member: {p}')
    if approved:
        raise ValueError(f'missing open inputs: {sorted(approved)}')


def main():
    DIST.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=DIST) as tmp:
        src=Path(tmp)/NAME
        stage(src,True)
        ball=Path(tmp)/(NAME+'.tar.gz')
        archive(src,ball)
        target=DIST/ball.name
        os.replace(ball,target)
        second=NAME+'-linux-x86_64.tar.gz'
        shutil.copyfile(target,Path(tmp)/second)
        os.replace(Path(tmp)/second,DIST/second)
        digest = hashlib.sha256(target.read_bytes()).hexdigest()
        sums = Path(tmp)/'SHA256SUMS'
        sums.write_text(f'{digest}  {second}\n', encoding='ascii')
        os.replace(sums,DIST/sums.name)
        print(digest,target)


if __name__=='__main__':
    main()
