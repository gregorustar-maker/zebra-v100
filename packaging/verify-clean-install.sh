#!/usr/bin/env bash
# Run from a trusted source tree. No load or unload without explicit consent.
set -euo pipefail
cd "$(dirname "$0")/.."
exec python3 -I - "$@" <<'PY'
import json, os, re, runpy, subprocess, sys, time
from pathlib import Path

receipt = dict(ready=False, dry_run=False, checks=[])
cli = '/usr/local/bin/zebra-v100'
unit = 'zebra-v100.service'
module = Path('/sys/module/nvidia_rs')

def check(ok, name):
    if not ok:
        raise ValueError(name)
    receipt['checks'].append(name)

def run(*cmd):
    p = subprocess.run(cmd, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if p.returncode:
        print(p.stderr, file=sys.stderr)
        raise ValueError(f'{cmd[0]} failed ({p.returncode})')
    return p.stdout.strip()

def cursor():
    run('journalctl','--sync')
    row = run('journalctl','-k','-n','1','--show-cursor','--no-pager')
    m = re.search(r'^-- cursor: (\S+)$', row, re.M)
    if not m:
        raise ValueError('kernel journal cursor missing')
    return m[1]

def journal(start):
    run('journalctl','--sync')
    out = run('journalctl','-k','--after-cursor='+start,'-o','cat','--no-pager')
    check(not re.search(r'\bXid\b',out,re.I), 'no new Xid')
    return out

def neighbours():
    return {d.name: z['driver'](d) for d in z['PCI'].glob('*')
            if z['text'](d/'vendor')=='0x10de' and z['text'](d/'class').startswith('0x03') and d not in cards}

def isolation():
    check(neighbours()==stock and all(v=='nvidia' for v in stock.values()), 'stock PCI bindings unchanged')
    if stock:
        check((module.parent/'nvidia').resolve()!=module.resolve() and
              z['text'](module.parent/'nvidia/version')=='580.178.04','separate stock module')

def snapshot(cached):
    run('systemctl','is-active',unit)
    check(module.is_dir() and z['discover']()==(cards,mode), 'module and inventory')
    isolation()
    status = run(cli,'status')
    check(mode in status and all(d.name in status for d in cards), 'status')
    seen = {}
    for d in cards:
        sn, result, pfns, bad, _ = z['info'](d)
        path = z['MAPS']/f'zebra-{sn}.zmap'
        data = z['read_map'](path)
        raw = z['verify'](data,sn,pfns)[3]
        if (z['driver'](d)!='nvidia_rs' or sn in seen or raw>bad or data!=z['read_map'](d/'nvidia_rs_zmap')
                or (cached and result!='CACHED')):
            raise ValueError('binding, duplicate serial or cache mismatch')
        seen[sn] = d.name
    check(len(seen)==len(cards), 'validated cache HIT' if cached else 'validated passports')
    rows = run(cli,'smi','--query-gpu=pci.bus_id','--format=csv,noheader').lower().splitlines()
    ids = [re.sub('^0000([0-9a-f]{4}:)',r'\1',s.strip()) for s in rows]
    check(sorted(ids)==sorted(seen.values()), 'SMI exposes only selected GV100s')
    return seen

try:
    if sys.argv[1:] not in (['--dry-run'], ['--cycle'], ['--install-and-cycle']):
        raise ValueError('select --dry-run, --cycle or --install-and-cycle (idle Linux lab only)')
    receipt['dry_run'] = sys.argv[1]=='--dry-run'
    check('DRY RUN' in run('./install.sh','--dry-run'), 'installer dry-run')
    check('dry-run' in run(sys.executable,'-I','packaging/bin/zebra-v100','status','--dry-run'), 'CLI dry-run')
    if not receipt['dry_run']:
        check(sys.platform=='linux' and os.geteuid()==0,'Linux root')
        os.environ['PATH']='/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin'
        z = runpy.run_path('packaging/bin/zebra-v100')
        cards,mode = z['discover']()
        check(1<=len(cards)<=16,'eligible inventory')
        stock = neighbours()
        receipt.update(mode=mode,gpus=len(cards),stock_gpus=len(stock))
        isolation()
        start = cursor()
        if sys.argv[1]=='--install-and-cycle':
            check(not module.exists() and not Path(cli).exists() and not list(z['MAPS'].glob('*.zmap')), 'clean start')
            run('./install.sh','--yes')
        check(run(cli,'--version')==z['VERSION'], 'installed CLI version')
        run(sys.executable,'-I','tools/extract_gv100_firmware.py','--family','gv100','--verify-pack',str(z['FW']/'580.178.04/gv100.fw'))
        check(True,'firmware verified')
        params = run('modinfo','-p','nvidia_rs')
        check(all(k+':' in params for k in ('v100_no_pmgr_sn','v100_zebra_fabric_sn','v100_zebra_fabric_ndiv','v100_zebra_fabric_mask')), 'V6.1 parameters')
        initial = snapshot(False)
        journal(start)
        stop = cursor()
        run('systemctl','stop',unit)
        check(not module.exists() and not z['STATE'].exists(), 'down')
        isolation()
        lines = journal(stop)
        for key,label in (('41430040','ACR'),('4752001a','GR')):
            for d in cards:
                values = re.findall(r'nvidia_rs '+re.escape(d.name)+r': bringup note '+key+r' (\w+)', lines)
                if not values or set(values)!={'00000000'}:
                    raise ValueError(label+' unload failed or missing; leave stopped, do not force rebind')
            check(True,label+' unload zero on every GPU')
        t0=time.monotonic_ns()
        run('systemctl','start',unit)
        receipt['cached_start_ms']=(time.monotonic_ns()-t0)/1e6
        check(snapshot(True)==initial, 'up: same serial to PCI mapping')
        journal(start)
        receipt['ready'] = True
    receipt['ok'] = True
except Exception as exc:
    receipt.update(ok=False,error=str(exc))
print(json.dumps(receipt,sort_keys=True))
sys.exit(0 if receipt['ok'] else 1)
PY
