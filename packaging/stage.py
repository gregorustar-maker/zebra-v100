#!/usr/bin/env python3
"""Allowlisted source staging for DKMS and the Linux x86_64 release."""
from pathlib import Path
import re
import shutil
import sys

ROOT = Path(__file__).resolve().parents[1]
BASE = ['Cargo.toml','Cargo.lock','rust-toolchain.toml','rustfmt.toml','Makefile','utils.mk','version.mk',
        'LICENSE','NOTICE.txt','licenses','abi','src','kernel-open','captures/gfx580','captures/golden','tests/oracles',
        'tests/gp106-runtime','tests/rom-fw-mock',
        'tools/check_kernel_module.py','tools/prepare_kernel_archive.py','tools/timer-timeout-build-product.py',
        'tools/stock_abi.py','tools/extract_gv100_firmware.py','tools/fetch_580_kernel_object.sh',
        'tools/rmapi_namespace_launcher.py','packaging/dkms.conf']
DIST = ['README.md','README.ru.md','docs/HOW_IT_WORKS.md','docs/CLEAN_INSTALL_GUIDE.md',
        'docs/RESCUE_CAPABILITIES.md','docs/README_RESCUE_MATRIX_SNIPPET.md',
        'packaging/zebra_doctor.py','packaging/zmap_tools.py',
        'packaging/zebra_inspector.py','packaging/zebra-v100-inspector.desktop',
        'packaging/verify-clean-install.sh','packaging/open-inputs.sha256','packaging/99-zebra-v100-headless.rules',
        'packaging/install.sh','packaging/upgrade.sh','packaging/uninstall.sh','packaging/zebra-v100.service','packaging/qualify.py',
        'packaging/stage.py','packaging/release.py','packaging/bin/zebra-v100','packaging/tests']


def stage(dst, dist=False):
    dst.mkdir(parents=True,exist_ok=False)
    # Build reports belong to the checker, not to the source distribution.
    for key in BASE + (DIST if dist else []):
        path = ROOT/key
        if not path.exists():
            raise FileNotFoundError(path)
        for src in sorted(path.rglob('*')) if path.is_dir() else [path]:
            # The legacy catalog oracle reads extracted vendor netlists from
            # analysis/gr-580. Keep the oracle and those blobs in the lab only.
            if src == ROOT/'src/nvidia/tests/gr_netlist.rs':
                continue
            # Private ROMs and their DCB/GPIO/voltage slices are not source inputs.
            if src.parent == ROOT/'src/nvidia/tests/fixtures' and src.suffix in ('.rom','.bin') and src.name != 'transport-trace.bin':
                continue
            if not src.is_file() or src.is_symlink() or src.name.startswith('.') or src.name.endswith('.mod.c'):
                continue
            if src.suffix in ('.ko','.mod','.cmd','.a','.o','.o_binary','.order','.symvers','.bak','.pyc','.fw','.zmap','.run'):
                continue
            target = dst/src.relative_to(ROOT)
            target.parent.mkdir(parents=True,exist_ok=True)
            if src.name in ('provenance.json','gpfifo-provenance.json'):
                # Preserve vendor-relative paths and hashes, not the lab's home directory.
                target.write_bytes(re.sub(rb'/(?:home|Users)/[^/"\n]+/nvidia-driver/', b'', src.read_bytes()))
            else:
                shutil.copyfile(src,target)
            target.chmod(0o755 if src.stat().st_mode & 0o111 else 0o644)
    if dist:
        (dst/'zebra-v100-inspector').symlink_to('packaging/bin/zebra-v100')
        for key in ['install.sh','uninstall.sh','dkms.conf','bin/zebra-v100']:
            (dst/Path(key).name).symlink_to('packaging/'+key)
    else:
        shutil.copyfile(dst/'packaging/dkms.conf',dst/'dkms.conf')


if __name__=='__main__':
    stage(Path(sys.argv[1]),'--release' in sys.argv[2:])
