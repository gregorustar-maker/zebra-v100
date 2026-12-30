#!/usr/bin/env python3
"""Portable tests: no root, real PCI accesses, module operations or host writes."""
import contextlib
import io
import json
import os
from pathlib import Path
import runpy
import subprocess as sp
import sys
import tempfile
import unittest
from unittest import mock

ROOT=Path(__file__).resolve().parents[2]
CLI=ROOT/'packaging/bin/zebra-v100'
Z=runpy.run_path(str(CLI))['main'].__globals__
SN='0123456789012'


def invoke(*args,ok=True):
    p=sp.run([sys.executable,'-I',str(CLI),*args],capture_output=True,text=True)
    if (p.returncode==0)!=ok or 'Traceback' in p.stderr:
        raise AssertionError((args,p.returncode,p.stdout,p.stderr))
    return p.stdout


class Zebra(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        dirs={k:self.root/k for k in ('PCI','MODULES','DEV','MISC','PROC','FW','MAPS')}
        for p in dirs.values():p.mkdir()
        patch=mock.patch.dict(Z,dict(dirs,STATE=self.root/'state',LOCK=self.root/'lock',PROFILES=self.root/'etc/profiles.conf'))
        patch.start();self.addCleanup(patch.stop)
        patch=mock.patch.dict(Z, QUALIFIED=self.root/'qualified.json', PARK=self.root/'parked', pause_pollers=contextlib.nullcontext,
                              qualify=lambda cards,mode: None)
        patch.start();self.addCleanup(patch.stop)

    def card(self,b,device='1db1',vendor='10de',cls='030200'):
        d=Z['PCI']/f'0000:{b:02x}:00.0';d.mkdir()
        (d/'resource0').touch()
        for k,v in (('vendor',vendor),('device',device),('class',cls)):
            (d/k).write_text('0x'+v+'\n')
        return d

    def test_usage(self):
        self.assertIn('calibrate',invoke('--help'))
        self.assertIn('sudo zebra-v100 update',invoke('--help'))
        self.assertIn('--check',invoke('update','--help'))
        self.assertIn('dry-run',invoke('status','--dry-run'))
        self.assertEqual(invoke('--version').strip(),'1.1.1')
        invoke('calibrate',ok=False);invoke('run',ok=False)
        for script in ('install.sh','uninstall.sh'):
            sp.run(['bash','-n',str(ROOT/script)],check=True)
            self.assertIn('DRY RUN',sp.check_output([str(ROOT/script),'--dry-run'],text=True))
        sp.run(['bash','-n',str(ROOT/'dkms.conf')],check=True)
        sp.run([sys.executable,str(ROOT/'tools/rmapi_namespace_launcher.py'),'--self-check'],capture_output=True,check=True)

    def test_auto_profile_scoping(self):
        cards=[self.card(1,'1db5'),self.card(2,'1db6')]
        policy={}
        Z['candidate'](cards[0],SN,policy)
        Z['candidate'](cards[1],'SECOND',policy)
        args=Z['module_args'](cards,'hybrid',policy=policy)
        self.assertIn('v100_no_pmgr_sn='+SN,args)
        self.assertIn('v100_zebra_fabric_ndiv=74,74',args)
        with self.assertRaises(ValueError):Z['candidate'](cards[0],SN,policy)
        self.assertFalse(Z['PROFILES'].exists())

    def test_transient_owner_and_inspection_error(self):
        busy=mock.Mock(returncode=0,stderr=b'')
        free=mock.Mock(returncode=1,stderr=b'')
        error=mock.Mock(returncode=1,stderr=b'inaccessible')
        with mock.patch.object(Z['shutil'],'which',return_value='/usr/bin/fuser'), mock.patch.object(Z['time'],'sleep'), \
             mock.patch.object(sp,'run',side_effect=[busy,free,error]+[busy]*5) as run:
            Z['idle'](['gpu'])
            with self.assertRaises(ValueError):Z['idle'](['gpu'])
            with self.assertRaises(ValueError):Z['idle'](['gpu'])
            self.assertEqual(run.call_count,8)

    def test_poller_restore_on_failure(self):
        pause=runpy.run_path(str(CLI))['pause_pollers']
        with mock.patch.object(sp,'run',side_effect=[mock.Mock(returncode=i) for i in (0,0,3,0)]) as run:
            with self.assertRaisesRegex(ValueError,'busy'):
                with pause():raise ValueError('busy')
            self.assertEqual(run.call_args_list[1].args[0],('systemctl','stop','cougar-lcd.service'))
            self.assertEqual(run.call_args_list[-1].args[0],['systemctl','--no-block','start','cougar-lcd.service'])

    def test_parked_down_restores_binding(self):
        card=self.card(1,'1db5')
        (card/'driver_override').write_text('nvidia_rs')
        bind=Z['PCI'].parent/'drivers/nvidia/bind'
        bind.parent.mkdir(parents=True);bind.touch()
        Z['record'](dict(drivers={card.name:'nvidia'},mode='hybrid',ready=True,loading=True,removed=[],uvm=False))
        Z['down'](True)
        self.assertTrue(Z['PARK'].exists() and not Z['STATE'].exists())
        self.assertFalse(bind.read_text())
        Z['down']()
        self.assertEqual(bind.read_text(),card.name)
        self.assertFalse(Z['PARK'].exists() or Z['STATE'].exists())

    def test_profiles(self):
        card=self.card(1)
        def args():return Z['module_args']([card],'dedicated')
        with mock.patch.object(sys,'platform','linux'), mock.patch.object(os,'geteuid',return_value=0), \
             mock.patch.dict(os.environ), contextlib.redirect_stdout(io.StringIO()),contextlib.redirect_stderr(io.StringIO()):
            # Model the owner check without relying on privileged filesystem operations.
            real=Path.stat
            def owned(p,*a,**kw):
                st=real(p,*a,**kw)
                return mock.Mock(st_uid=0,st_mode=st.st_mode)
            with mock.patch.object(Path,'stat',owned):
                def cmd(*a): Z['main'](['profile',*a])
                default=args()
                cmd('set',SN,'xbar_ndiv=74')
                self.assertNotIn('v100_no_pmgr_sn=', ' '.join(args()))
                cmd('set','BOARD01','no_pmgr=1')
                self.assertIn('v100_no_pmgr_sn=BOARD01',args())
                cmd('set','BOARD02','no_pmgr=1','xbar_ndiv=163')
                self.assertIn('v100_zebra_fabric_sn='+SN+',BOARD02',args())
                self.assertIn('v100_zebra_fabric_mask=1,1',args())
                self.assertIn('v100_zebra_fabric_ndiv=74,163',args())
                with contextlib.redirect_stdout(io.StringIO()) as out:cmd('list')
                self.assertIn(SN+' xbar_ndiv=74',out.getvalue())
                for bad in ('xbar_ndiv=73','xbar_ndiv=164','no_pmgr=2','a=b','no_pmgr=1,2'):
                    with self.assertRaises(ValueError):cmd('set',SN,bad)
                with self.assertRaises(ValueError):cmd('set','../etc','no_pmgr=1')
                for key in (SN,'BOARD01','BOARD02'):cmd('clear',key)
                self.assertEqual(args(),default)
                Z['PROFILES'].write_text('BOARD01 no_pmgr=1\nBOARD01 xbar_ndiv=74\n')
                with self.assertRaises(ValueError):args()

    def test_verify_clean_install(self):
        script=ROOT/'packaging/verify-clean-install.sh'
        receipt=json.loads(sp.check_output([str(script),'--dry-run'],text=True))
        self.assertTrue(receipt['ok'] and receipt['dry_run'])
        self.assertFalse(receipt['ready'])
        bad=sp.run([str(script)],text=True,capture_output=True)
        self.assertNotEqual(bad.returncode,0)
        self.assertFalse(json.loads(bad.stdout)['ok'])

    def test_pack_unpack(self):
        for v,size in ((1,1<<20),(2,1<<19),(2,1<<20)):
            bits=self.root/'in';out=self.root/'out';zmap=self.root/'passport'
            bits.write_bytes(b'\x08'+bytes(size-2)+b'\x80')
            invoke('zmap','pack',bits,zmap,'--serial',SN,'--version',str(v))
            self.assertEqual(zmap.stat().st_size,size+64)
            self.assertIn(f'total_pfns={size*8}',invoke('zmap','verify',zmap,'--serial',SN))
            self.assertEqual(invoke('zmap','verify',zmap,'--serial-only').strip(),SN)
            invoke('zmap','unpack',zmap,out,'--serial',SN)
            self.assertEqual(out.read_bytes(),bits.read_bytes())
            invoke('zmap','verify',zmap,'--serial','WRONG1',ok=False)
            if v==2 and size==1<<19:
                invoke('zmap','pack',bits,zmap,'--serial',SN,'--version','1',ok=False)
            invoke('zmap','pack',bits,zmap,'--serial','../hack',ok=False)
            invoke('zmap','unpack',zmap,zmap,ok=False)

    def test_corruption(self):
        for bits in (bytes(1<<19),bytes(1<<20)):
            data=Z['pack'](bits,SN)
            for i in [0,8,12,16,39,40,44,48,52,63,64,len(data)-1]:
                bad=bytearray(data);bad[i]^=1
                with self.assertRaises(ValueError):Z['verify'](bad,SN)
            for bad in (data[:-1],data+b'\0',data[:63]):
                with self.assertRaises(ValueError):Z['verify'](bad)
            with self.assertRaises(ValueError):Z['verify'](data,SN,4194304 if len(bits)>524288 else 8388608)

    @unittest.skipUnless(os.getenv('NV_RS_ZEBRA_MAPS'),'private fixture directory not supplied')
    def test_real_v1(self):
        serials=os.environ['NV_RS_ZEBRA_SERIALS'].split(',')
        self.assertEqual(len(serials),4)
        for sn,n in zip(serials,(262397,1049941,1181766)):
            path=Path(os.environ['NV_RS_ZEBRA_MAPS'])/f'zebra-{sn}.zmap'
            self.assertIn(f'v1 total_pfns=8388608 raw_bad_pfns={n}',invoke('zmap','verify',path,'--serial',sn))
            out=self.root/(sn+'.bin')
            invoke('zmap','unpack',path,out)
            self.assertEqual(Z['pack'](out.read_bytes(),sn,1),path.read_bytes())
            self.assertEqual(Z['verify'](Z['pack'](out.read_bytes(),sn))[:4],(sn,2,8388608,n))

    def test_devices(self):
        self.card(100,'1234','8086','030000')
        self.card(101,'1db5','10de','040300')
        ids=list(Z['MODELS'])
        for i in range(1,18):
            self.card(i,ids[(i-1)%len(ids)])
            cards,mode=Z['discover']()
            self.assertEqual((len(cards),mode),(i,'dedicated'))
            if i==17:
                with self.assertRaises(ValueError):Z['module_args'](cards,mode)
                break
            args=Z['module_args'](cards,mode)
            self.assertEqual(len(args[0].split(',')),i)
            self.assertIn('compat_chardev_major=1',args)
        rtx=self.card(200,'2684','10de','030000')
        self.assertEqual(Z['discover']()[1],'hybrid')
        self.assertFalse(Z['eligible'](rtx))

    def test_guards(self):
        d=self.card(1,'1dba','10de','030000')
        self.assertTrue(Z['eligible'](d))
        (d/'boot_vga').write_text('1')
        self.assertFalse(Z['eligible'](d))
        (d/'boot_vga').write_text('0')
        (d/'subsystem_vendor').write_text('0x10de');(d/'subsystem_device').write_text('0x12eb')
        self.assertFalse(Z['eligible'](d))
        d=self.card(2);(d/'driver_override').write_text('vfio-pci')
        with self.assertRaises(ValueError):Z['preflight'](d)
        with self.assertRaises(ValueError):Z['module_args']([d],'hybrid','../hack')
        self.assertIn('v100_zebra_rescan_serial='+SN,Z['module_args']([d],'hybrid',SN))
        self.assertIn('v100_zebra_rescan=1',Z['module_args']([d],'hybrid','*'))

    def publish(self,d,index,result='HEALTHY'):
        sn=f'{index:013}'
        target=Z['MODULES']/'nvidia_rs';target.mkdir(exist_ok=True)
        (d/'driver').symlink_to(target)
        n=8388608 if index%2==0 else 4194304
        (d/'nvidia_rs_zebra').write_text(f'{sn} {result} {n} {0 if result=="HEALTHY" else 33} 100')
        (d/'nvidia_rs_zmap').write_bytes(Z['pack'](bytes(n//8),sn,1 if result=='CACHED' and n==8388608 else 2))
        hw=d/'hwmon/hwmon0';hw.mkdir(parents=True)
        (hw/'gpc_clock_mhz').write_text('1290');(hw/'temp1_input').write_text('53000')
        return sn

    def test_export_and_status(self):
        cards=[]
        for i,result in enumerate(('CACHED','HEALTHY','CALIBRATED')):
            d=self.card(i+1,'1db1' if i%2 else '1db5');cards.append(d)
            sn=self.publish(d,i,result)
            with contextlib.redirect_stdout(io.StringIO()):Z['save'](d)
            path=Z['MAPS']/f'zebra-{sn}.zmap'
            self.assertEqual(path.read_bytes(),(d/'nvidia_rs_zmap').read_bytes())
            ino=path.stat().st_ino;Z['save'](d);self.assertEqual(path.stat().st_ino,ino)
            if i==0:
                (d/'nvidia_rs_zmap').write_bytes(b'bad')
                with self.assertRaises(ValueError):Z['save'](d)
                self.assertEqual(path.stat().st_ino,ino)
        self.card(4,'2684')
        with contextlib.redirect_stdout(io.StringIO()) as out:
            Z['main'](['status','--dry-run']);Z['main'](['zmap','list'])
        for field in ('CACHED 0.1s','HEALTHY','CALIBRATED','hybrid','53','1290','v1','v2','100.00','16.000'):
            self.assertIn(field,out.getvalue())
        path=Z['MAPS']/'zebra-0000000000002.zmap'
        path.unlink();path.symlink_to(self.root/'not-a-map')
        with self.assertRaises(ValueError):Z['save'](cards[-1])

    def test_hybrid_namespace(self):
        cards=[self.card(i+1) for i in range(3)]
        self.card(5,'2684')
        Z['LOCK'].touch()
        for i,d in enumerate(cards):
            self.publish(d,i)
            node=Z['DEV']/f'nvidia-rs-rmapi-gpu{2-i}'
            node.symlink_to('/dev/null')
            m=Z['MISC']/node.name;m.mkdir();(m/'device').symlink_to(d)
        with mock.patch.object(os,'geteuid',return_value=0),mock.patch.object(os,'execv') as run:
            Z['main'](['smi','-L'])
            cmd=run.call_args.args[1]
            self.assertEqual(cmd[-3:],['--','nvidia-smi','-L'])
            self.assertIn('0=0000:03:00.0',cmd)
            self.assertNotIn('0000:05:00.0',' '.join(cmd))
            self.assertEqual(cmd.count('--gpu-node'),3)
            Z['main'](['run','python3','-c','print(1)'])
            self.assertEqual(run.call_args.args[1][-4:],['--','python3','-c','print(1)'])

    def test_dedicated_transaction(self):
        Z['LOCK'].touch()
        cards=[self.card(i+1,'1db1' if i%2 else '1db5') for i in range(3)]
        fw=Z['FW']/'580.178.04/gv100.fw';fw.parent.mkdir();fw.touch()
        params='\n'.join(s.split('=')[0]+':test' for s in Z['module_args'](cards,'dedicated'))
        log=[]
        def call(*args):
            log.append(args)
            if args[:2]==('modprobe','nvidia_rs'):
                for i,d in enumerate(cards):self.publish(d,i)
                k=Z['MODULES']/'nvidia_rs';(k/'holders').mkdir();(k/'parameters').mkdir()
                (k/'parameters/pci_target').write_text(args[2].split('=')[1])
                (Z['MODULES']/'nvidia').symlink_to(k)
                (Z['DEV']/'nvidia-rs-uvm').symlink_to('/dev/null')
                (Z['DEV']/'nvidia-rs-rmapi-ctl').symlink_to('/dev/null')
            if args[:2]==('rmmod','nvidia_rs'):
                for d in cards:(d/'driver').unlink()
                (Z['MODULES']/'nvidia').unlink()
        # Simulate char device rdev without mknod or privileged operations.
        original=Path.stat
        def stat(p,*a,**kw):
            if p.parent==Z['DEV'] and p.name in ('nvidiactl','nvidia0','nvidia1','nvidia2'):
                return mock.Mock(st_mode=0o20666,st_rdev=os.makedev(195,255 if p.name=='nvidiactl' else int(p.name[-1])))
            return original(p,*a,**kw)
        with mock.patch.dict(Z,{'call':call,'idle':lambda nodes:None,'minors':lambda ds:{d.name:(i,'') for i,d in enumerate(ds)}}), \
             mock.patch.object(sp,'check_output',return_value=params), mock.patch.object(Path,'stat',stat),contextlib.redirect_stdout(io.StringIO()):
            Z['up']();Z['up']()
            self.assertEqual(len(list(Z['MAPS'].glob('*.zmap'))),3)
            self.assertTrue((Z['DEV']/'nvidia-uvm').is_symlink())
            with mock.patch.object(os,'execvp',side_effect=SystemExit) as execute:
                with self.assertRaises(SystemExit):Z['launch'](['python3','-V'])
                execute.assert_called_once_with('python3',['python3','-V'])
            Z['down']()
            self.assertFalse(Z['STATE'].exists());self.assertFalse((Z['DEV']/'nvidia-uvm').is_symlink())
        self.assertEqual([x[0] for x in log].count('modprobe'),1)

    def test_hybrid_failed_load_rolls_back_without_unloading_stock(self):
        stock=Z['MODULES']/'nvidia';stock.mkdir();(stock/'version').write_text('580.178.04')
        rtx=self.card(1,'2684','10de','030000'); (rtx/'driver').symlink_to(stock)
        cards=[self.card(i) for i in (3,4,5)]
        fw=Z['FW']/'580.178.04/gv100.fw';fw.parent.mkdir();fw.touch()
        params='\n'.join(s.split('=')[0]+':test' for s in Z['module_args'](cards,'hybrid'))
        actions=[]
        def action(*args):
            actions.append(args)
            if args[0]=='modprobe':
                self.assertEqual(args[1],'nvidia_rs')
                self.assertIn('compat_chardev_major=0',args)
                self.assertNotIn(rtx.name,' '.join(args))
                self.assertTrue(all((d/'driver_override').read_text()=='nvidia_rs' for d in cards))
                raise sp.CalledProcessError(1,args)
        with mock.patch.dict(Z,{'call':action,'idle':lambda nodes:None}), \
             mock.patch.object(sp,'check_output',return_value=params), contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(sp.CalledProcessError):Z['up']()
        self.assertTrue(all(not (d/'driver_override').read_text().strip() for d in cards))
        self.assertFalse(any(args[0]=='rmmod' for args in actions))
        self.assertFalse((rtx/'driver_override').exists());self.assertEqual(Z['driver'](rtx),'nvidia')
        self.assertFalse(Z['STATE'].exists())


if __name__=='__main__':unittest.main(verbosity=2)
