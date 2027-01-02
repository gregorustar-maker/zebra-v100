#!/usr/bin/python3 -I
"""Local GV100 inspector. One read-only snapshot for CLI, Tk and JSON export."""
import argparse
import json
import os
import re
import runpy
import sys
from pathlib import Path

D = runpy.run_path(str(Path(__file__).resolve().with_name('zebra_doctor.py')))
TITLE = 'Zebra V100 Inspector v1.2.0'
TABS = ('Adapter (Адаптер)', 'Sensors 1 Hz (Датчики)', 'Host & Bus (Шина и BAR)',
        'Quarantine Log (Журнал карантина)')
GROUPS = ('GPU & Identification', 'HBM2 Memory & Page Map (.zmap v2)',
          'Clocks, Power & Thermal', 'NVLink 2.0 & Active Kernel Flags')
BG, PANEL, EDGE, FIELD = '#1d2025', '#23272e', '#383e49', '#171a1f'
TEXT, DIM, GOOD, WARN, BAD = '#e0e3e7', '#b0b7c1', '#a8d4b7', '#dec48f', '#d6a5a5'
NA = '—'


def clean(text):
    return ''.join(c for c in text if c.isprintable())[:128] or None


def number(text):
    if re.fullmatch(r'-?(?:[0-9]{1,16}|0[xX][a-fA-F0-9]{1,12})', text):
        return int(text, 16 if 'x' in text.lower() else 10)


def state(text):
    if text.lower() in ('y', '1', 'true', 'on'):
        return True
    if text.lower() in ('n', '0', 'false', 'off'):
        return False


def passport(text):
    fields = text.split()
    if len(fields) == 5 and re.fullmatch(r'[A-Za-z0-9_-]{6,20}', fields[0]):
        total, bad, ms = map(number, fields[2:])
        if (fields[1] in ('HEALTHY', 'CACHED', 'CALIBRATED') and total in (4194304, 8388608)
                and bad is not None and 0 <= bad <= total and ms is not None and ms >= 0):
            return fields[0], fields[1], total, bad, ms
    return (None,) * 5


def sensors(fs, dev, metrics) -> dict:
    hw = fs.entries(dev/'hwmon', 'hwmon*')
    if not hw:
        hw = [h for h in fs.entries('sys/class/hwmon', 'hwmon*') if fs.target(h/'device') == dev.name]

    def read(name, scale=1, maximum=10000000):
        for h in hw:
            value = number(fs.text(h/name))
            if value is not None and 0 <= value <= maximum * scale:
                return value / scale

    def clock(domain):
        khz = metrics.get(domain+'_khz')
        if khz and 0 < khz <= 5000000:
            return khz / 1000
        return read(domain+'_clock_mhz', maximum=5000) or None

    memory = clock('mem')
    # GV100 HBM2: 27 MHz reference, /2. Do not equate a requested target
    # with a locked PLL. hwmon may truncate the half-MHz component.
    ndiv = round(memory / 13.5) if memory else None
    if memory and ndiv and abs(memory - ndiv * 13.5) > 0.51:
        ndiv = None
    temp = read('temp1_input', 1000, 150)
    memtemp = None
    for h in hw:
        for label in fs.entries(h, 'temp*_label'):
            if fs.text(label).lower() in ('mem', 'hbm', 'hbm2', 'memory', 'vram'):
                value = number(fs.text(h/label.name.replace('_label', '_input')))
                if value is not None and 0 < value <= 150000:
                    memtemp = value / 1000
    if memtemp is None:
        memtemp = read('temp3_input', 1000, 150) or None
    isolated = metrics.get('open_loop') == 1
    power = None if isolated else read('power1_input', 1000000, 2000)
    if not isolated and power is None:
        power = read('power1_average', 1000000, 2000)
    return dict(gpc_mhz=clock('gpc'), hbm_mhz=memory, hbm_ndiv=ndiv,
                xbar_mhz=clock('xbar'), sys_mhz=clock('sys'), nvd_mhz=clock('nvd'),
                gpu_c=temp or None, hbm_c=memtemp, voltage_mv=read('in0_input', maximum=2500) or None,
                power_w=power, power_mode='Open-Loop (No PMGR)' if isolated else
                'Hardware Wattmeter' if power else None,
                gpu_pct=read('gpu_util_pct', maximum=100), mem_pct=read('mem_util_pct', maximum=100),
                pstate=next((v for h in hw if (v := clean(fs.text(h/'pstate')))), None))


def adapter(fs, dev, chip, mode, checks):
    loss = next((r['reason'] for r in checks if r.get('pcie_state') == 'PCIE_LINK_DOWN'), None)
    if loss:
        # Construct the normal schema without reading telemetry on a failed path.
        class Offline:
            def text(self, path): return ''
            def target(self, path): return ''
            def entries(self, *args): return []
        fs = Offline()
    module = Path('sys/module/nvidia_rs')
    def param(name):
        return fs.text(module/'parameters'/name)

    sn, status, total, masked, ms = passport(fs.text(dev/'nvidia_rs_zebra'))
    metrics = {}
    for item in fs.text(dev/'nvidia_rs_metrics').split():
        key, _, raw = item.partition('=')
        if (value := number(raw)) is not None:
            metrics[key] = value
    owner = fs.target(dev/'driver')
    ours = bool(sn or metrics or owner == 'nvidia_rs')
    zebra = bool(sn and state(param('v100_zebra_mask')) is not False)
    ecid = bool(sn and metrics.get('ecid', bool(re.fullmatch('ECID[0-9A-F]{16}', sn))) == 1)
    model = D['MODELS'][chip]
    if chip == '1db7' and total:
        model = 'FHHL-16GB' if total == 4194304 else 'DGXS-32GB'
    model = ('Quadro GV100' if chip == '1dba' else 'Tesla '+model if chip == '1df6'
             else 'Tesla V100-'+model)
    bios = metrics.get('bios')
    vbios = ('.'.join(f'{v:02X}' for v in bios.to_bytes(5, 'big')) if bios and 0 < bios < 1 << 40
             else clean(fs.text(dev/'vbios_version')))
    driver = (clean(fs.text(module/'version') or param('driver_version')) if ours else
              clean(fs.text(dev/'driver/module/version')))
    if ours and state(param('compat_chardev_major')) is not None:
        mode = 'Dedicated' if state(param('compat_chardev_major')) else 'Hybrid'
    links = []
    for prefix in ('current', 'max'):
        gen = D['generation'](fs.text(dev/(prefix+'_link_speed')))
        width = number(fs.text(dev/(prefix+'_link_width')))
        links.append(f'Gen{gen or "?"} x{width or "?"}')
    bridges = [r['message'].split(': ACS')[0] for r in checks if r['check'] == 'acs']
    switches = [s.split(' [')[0] for s in bridges if 'PLX/' in s]
    test = metrics.get('test_pfn')
    if test is None or total is None or not 0 <= test < total:
        test = None
    added = 0
    bad = live = live_gib = percent = None
    if total and masked is not None:
        added = int(test is not None and metrics.get('test_added') == 1 and masked < total)
        bad = masked + added
        live = (total - bad) / 256
        live_gib = live / 1024
        percent = live * 25600 / total
    ecc = state(param('disable_ecc')) if ours else None
    ecc_mode = clean(fs.text(dev/'ecc_mode')) or ('Disabled' if ecc or zebra else None)
    virtual = zebra and metrics.get('gr_kib') == 64
    memory = dict(status=status, load_ms=ms, total_pfns=total, physical_mib=total // 256 if total else None,
                  live_mib=live, live_gib=live_gib,
                  live_percent=percent,
                  boot_masked_pfns=masked, masked_pfns=bad, masked_mib=bad / 256 if bad is not None else None,
                  pbl_entries=metrics.get('pbl'), pbl_added_pfns=metrics.get('pbl_added'),
                  session_faults=metrics.get('session_faults'), test_pfn=test, test_added=added,
                  allocator=('4 KiB PFN · 64 KiB GR' if virtual else '4 KiB PFN') if zebra else None,
                  ecc=ecc_mode)
    s = sensors(fs, dev, metrics)
    nd = s['hbm_ndiv']
    stock = 82 if chip == '1df6' else 65
    s['hbm_steps'] = metrics.get('hbm_steps')
    s['hbm_mode'] = (None if not nd else 'Stock' if nd == stock else
                     'Underclock Rescue' if nd < stock else 'Unlocked')
    cap = metrics.get('xbar_cap', 0)
    s['xbar_cap_ndiv'] = cap if 74 <= cap <= 163 else None
    s['guard'] = None
    if ours and s['gpu_c'] is not None:
        s['guard'] = 'Critical' if s['gpu_c'] >= 81 else 'High' if s['gpu_c'] >= 75 else 'Normal'
    active = metrics.get('active', 0) & 63
    disabled = ((number(param('v100_nvlink_disable_mask')) or 0) & 63 if ours else 0)
    disabled |= metrics.get('masked', 0) & 63
    failed = metrics.get('failed', 0) & 63
    ports = {}
    for i in range(6):
        bit = 1 << i
        ports[f'L{i}'] = ('MASKED' if (disabled | failed) & bit else 'ACTIVE' if active & bit else
                          'OFF' if 'active' in metrics or (ours and state(param('nvlink')) is False) else None)
    rescue = state(param('v100_hbm_underclock_rescue')) if ours else None
    flags = [name for name, enabled in (
        ('ZEBRA_MASK', zebra), ('VIRTUAL_GR_64K', virtual), ('ECID_FUSE_ID', ecid),
        ('NO_PMGR_OPEN_LOOP', metrics.get('open_loop') == 1), ('XBAR_CAP', s['xbar_cap_ndiv']),
        ('HBM_STEPDOWN', rescue or metrics.get('hbm_steps', 0) > 0),
        ('NVLINK_MASK', disabled | failed)) if enabled]
    if loss:
        memory['status'] = 'PCIE_LINK_DOWN'
        flags.append('PCIE_LINK_DOWN')
    return dict(bdf=dev.name, model=model, chip='GV100', pci_id='10de:'+chip, mode=mode,
                board_id=sn, id_source=('Silicon Fuse ECID' if ecid else 'InfoROM OBD') if sn else None,
                vbios=vbios, driver=owner or None, driver_version=driver, bus='PCIE_LINK_DOWN: '+loss if loss else 'PCIe '+' @ '.join(links),
                switches=switches, memory=memory, sensors=s, nvlink=ports, nvlink_failed_mask=failed,
                flags=flags, bus_checks=checks)


def collect(sysroot='/') -> dict:
    fs = D['Snapshot'](sysroot)
    report = D['diagnose'](sysroot)
    cards = []
    mode = 'Hybrid' if report['other_nvidia'] else 'Dedicated'
    for bdf in report['gpus']:
        try:
            dev = fs.resolve(Path('sys/bus/pci/devices')/bdf)
        except (ValueError, RuntimeError, OSError):
            continue
        chip = fs.text(dev/'device').lower().removeprefix('0x')
        if chip not in D['MODELS']:
            continue
        checks = [r for r in report['checks'] if r['bdf'] == bdf and r['check'] in
                  ('BAR0', 'BAR1', 'rom', 'link', 'acs', 'driver', 'headless')]
        cards.append(adapter(fs, dev, chip, mode, checks))
    return dict(version='1.2.0', host=report['dmi'], other_nvidia=report['other_nvidia'],
                host_checks=[r for r in report['checks'] if not r['bdf']], gpus=cards)


def fmt(value, unit='', precision=None):
    if value is None:
        return NA
    if precision is not None:
        return f'{value:.{precision}f}'+unit
    return (f'{value:g}' if isinstance(value, float) else str(value))+unit


def sections(card):
    m, s = card['memory'], card['sensors']
    pbl = m['pbl_entries']
    mhz = lambda key: fmt(s[key+'_mhz'], ' MHz')
    return [
        [('Board', card['model']), ('Chip / PCI ID', card['chip']+'  '+card['pci_id']),
         ('PCI BDF', card['bdf']), ('Bus', card['bus']), ('PLX / PEX', ', '.join(card['switches']) or NA),
         ('Board ID', fmt(card['board_id'])), ('Source', fmt(card['id_source'])), ('VBIOS', fmt(card['vbios'])),
         ('Driver / Mode', f"{card['driver'] or NA} {card['driver_version'] or NA} · {card['mode']}")],
        [('Physical', f"{fmt(m['physical_mib'], ' MiB')} · {fmt(m['total_pfns'], ' PFNs')}"),
         ('Passport', fmt(m['status'])+' · '+fmt(m['load_ms'], ' ms')),
         ('Live', fmt(m['live_mib'], ' MiB', 2)+' / '+fmt(m['live_gib'], ' GiB', 3)),
         ('Live ratio', fmt(m['live_percent'], '%', 3)),
         ('Masked (4 KiB)', fmt(m['masked_mib'], ' MiB', 3)+' · '+fmt(m['masked_pfns'], ' PFNs')),
         ('InfoROM PBL', 'Unreadable' if pbl is not None and pbl < 0 else fmt(pbl, ' entries')),
         ('New faults', fmt(m['session_faults'])), ('Allocator', fmt(m['allocator'])), ('ECC', fmt(m['ecc']))],
        [('GPC', mhz('gpc')), ('HBM2', mhz('hbm')+' · NDIV '+fmt(s['hbm_ndiv'])),
         ('HBM2 mode', fmt(s['hbm_mode'])), ('XBAR', mhz('xbar')+' · Cap NDIV '+fmt(s['xbar_cap_ndiv'])),
         ('SYS / NVD', mhz('sys')+' / '+mhz('nvd')), ('Power', fmt(s['power_mode'])),
         ('Rail', fmt(s['voltage_mv'], ' mV')+' · '+fmt(s['power_w'], ' W', 2)),
         ('GPU / HBM2', fmt(s['gpu_c'], ' °C')+' / '+fmt(s['hbm_c'], ' °C')),
         ('Thermal', fmt(s['guard'])+' · 75 / 81 °C')],
        [(k, fmt(v)) for k, v in card['nvlink'].items()] +
        [('FAILED', ', '.join(f'L{i}' for i in range(6) if card['nvlink_failed_mask'] >> i & 1) or NA),
         ('Flags', '  '.join(card['flags']) or NA)]]


def details(report, card):
    s, m = card['sensors'], card['memory']
    readings = sections(card)[2] + [('GPU busy', fmt(s['gpu_pct'], '%')), ('Memory busy', fmt(s['mem_pct'], '%')),
                                    ('Performance state', fmt(s['pstate'])), ('HBM2 backoffs', fmt(s['hbm_steps']))]
    bus = list(report['host'].items()) + [(r['check']+' · '+r['status'], r['message'])
            for r in card['bus_checks']+report['host_checks']]
    log = [('Map', fmt(m['status'])), ('At load', fmt(m['boot_masked_pfns'], ' PFNs')),
           ('PBL overlay', fmt(m['pbl_added_pfns'], ' added PFNs')),
           ('FBPA SBE + DBE this session', fmt(m['session_faults'])), ('RM self-test PFN', fmt(m['test_pfn'])),
           ('Self-test exclusions', fmt(m['test_added'])), ('Total excluded', fmt(m['masked_pfns'], ' PFNs'))]
    return readings, bus, log


def summary(report):
    lines = [TITLE]
    for i, card in enumerate(report['gpus'], 1):
        lines.append(f"\nGPU {i} / {len(report['gpus'])}  {card['bdf']}")
        for title, rows in zip(GROUPS + TABS[1:], sections(card)+list(details(report, card))):
            lines.append('['+title+']')
            lines.extend(f'{name:28} {value or NA}' for name, value in rows)
    if not report['gpus']:
        lines.append('No supported GV100 visible.')
    return '\n'.join(lines)


def encode(report):
    return json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True)


class Inspector:
    def __init__(self, root, tk, ttk, sysroot):
        self.root, self.sysroot, self.selected = root, sysroot, None
        root.title(TITLE)
        root.configure(bg=BG)
        root.minsize(890, 650)
        root.option_add('*TCombobox*Listbox.background', FIELD)
        root.option_add('*TCombobox*Listbox.foreground', TEXT)
        style = ttk.Style(root)
        style.theme_use('clam')
        style.configure('.', background=PANEL, foreground=TEXT, bordercolor=EDGE,
                        darkcolor=EDGE, lightcolor=EDGE, focuscolor=EDGE, fieldbackground=FIELD)
        style.configure('TNotebook', background=BG, tabmargins=0)
        style.configure('TNotebook.Tab', padding=(12, 7), background=BG, foreground=DIM)
        style.map('TNotebook.Tab', background=[('selected', PANEL)], foreground=[('selected', TEXT)])
        style.map('TButton', background=[('active', EDGE)])
        style.map('TCombobox', fieldbackground=[('readonly', FIELD)], foreground=[('readonly', TEXT)],
                  selectbackground=[('readonly', FIELD)], selectforeground=[('readonly', TEXT)])
        style.configure('TCombobox', arrowcolor=DIM, padding=5)
        style.configure('TButton', padding=(9, 5))
        style.configure('TLabelframe.Label', foreground=TEXT)
        bar = tk.Frame(root, bg=BG)
        bar.pack(side='bottom', fill='x', padx=9, pady=9)
        self.picker = ttk.Combobox(bar, state='readonly', font='TkFixedFont')
        self.picker.pack(side='left', fill='x', expand=True)
        self.picker.bind('<<ComboboxSelected>>', self.choose)
        for title, command in [('Export JSON', self.export), ('Refresh', self.refresh), ('Close', root.destroy)]:
            ttk.Button(bar, text=title, command=command).pack(side='left', padx=(6, 0))
        tabs = ttk.Notebook(root)
        tabs.pack(fill='both', expand=True, padx=8, pady=(8, 0))
        pages = [ttk.Frame(tabs, padding=6) for _ in TABS]
        for title, page in zip(TABS, pages):
            tabs.add(page, text=title)
        main = pages[0]
        for i in range(2):
            main.columnconfigure(i, weight=1, uniform='pair')
            main.rowconfigure(i, weight=1)
        self.fields, self.logs = [], []
        for i, title in enumerate(GROUPS):
            box = ttk.LabelFrame(main, text=' '+title+' ', padding=7)
            box.grid(row=i//2, column=i%2, sticky='nsew', padx=4, pady=4)
            if i == 3:
                for j in range(3):
                    box.columnconfigure(j, weight=1, uniform='port')
                for j in range(6):
                    cell = tk.Label(box, bg=FIELD, fg=DIM, font='TkFixedFont', pady=9, width=11)
                    cell.grid(row=j//3, column=j%3, sticky='ew', padx=2, pady=2)
                    self.fields.append((None, cell))
                for j in (2, 3):
                    line = tk.Label(box, bg=FIELD, fg=DIM, font='TkFixedFont', anchor='w',
                                    justify='left', wraplength=390, padx=6, pady=6)
                    line.grid(row=j, column=0, columnspan=3, sticky='ew', padx=2, pady=3)
                    self.fields.append((None, line))
                continue
            box.columnconfigure(1, weight=1)
            for j in range(9):
                key = tk.Label(box, bg=PANEL, fg=DIM, anchor='w')
                key.grid(row=j, column=0, sticky='ew', padx=(0, 7))
                val = tk.Label(box, bg=FIELD, fg=TEXT, font='TkFixedFont', anchor='w', width=34, padx=5)
                val.grid(row=j, column=1, sticky='ew', pady=1)
                self.fields.append((key, val))
            if i == 1:
                self.scale = tk.Canvas(box, height=8, bg=FIELD, highlightthickness=0, width=1)
                self.scale.grid(row=9, column=0, columnspan=2, sticky='ew', pady=(5, 0))
                self.scale.bind('<Configure>', lambda e: self.draw_scale())
        for page in pages[1:]:
            view = tk.Text(page, bg=FIELD, fg=TEXT, font='TkFixedFont', width=1, height=1, relief='flat',
                           wrap='word', padx=14, pady=12, spacing1=5, state='disabled', selectbackground=EDGE)
            scroll = ttk.Scrollbar(page, command=view.yview)
            scroll.pack(side='right', fill='y')
            view.configure(yscrollcommand=scroll.set)
            view.pack(fill='both', expand=True)
            self.logs.append(view)
        self.tick()

    def choose(self, event):
        index = self.picker.current()
        if index >= 0:
            self.selected = self.report['gpus'][index]['bdf']
            self.render()

    def draw_scale(self):
        self.scale.delete('all')
        if getattr(self, 'ratio', None) is not None:
            width = self.scale.winfo_width()
            split = width * self.ratio / 100
            self.scale.create_rectangle(0, 0, split, 8, fill=GOOD, outline='')
            self.scale.create_rectangle(split, 0, width, 8, fill=BAD, outline='')

    def render(self):
        cards = self.report['gpus']
        idx = next((i for i, c in enumerate(cards) if c['bdf'] == self.selected), 0)
        card = cards[idx] if cards else None
        self.selected = card['bdf'] if card else None
        labels = [f"[GPU {i+1} / {len(cards)}] {c['bdf']} — {c['model']} "
                  f"({fmt(c['memory']['live_gib'], ' GiB', 3)} · {fmt(c['memory']['status'])})"
                  for i, c in enumerate(cards)]
        self.picker.configure(values=labels)
        if card:
            self.picker.current(idx)
        else:
            self.picker.set('No supported GV100 visible')
        self.ratio = card['memory']['live_percent'] if card else None
        self.draw_scale()
        rows = [r for group in sections(card) for r in group] if card else [('', NA)]*len(self.fields)
        for (key, val), (name, value) in zip(self.fields, rows):
            color = (BAD if value.startswith('Critical') or (name == 'FAILED' and value != NA) else
                     WARN if value.startswith(('MASKED', 'High', 'Open-Loop', 'Underclock', 'Unreadable')) else
                     GOOD if value.startswith(('ACTIVE', 'Normal', 'CACHED', 'HEALTHY', 'CALIBRATED')) else TEXT)
            if key is not None:
                key.configure(text=name)
            val.configure(text=value if key is not None else f'{name}  {value}', fg=color)
        for view, data in zip(self.logs, details(self.report, card) if card else [[], [], []]):
            text = '\n'.join(f'{name:29} {v or NA}' for name, v in data)
            if view.get('1.0', 'end-1c') != text:
                first = view.yview()[0]
                view.configure(state='normal')
                view.delete('1.0', 'end')
                view.insert('end', text)
                view.configure(state='disabled')
                view.yview_moveto(first)

    def refresh(self):
        self.report = collect(self.sysroot)
        self.render()

    def tick(self):
        self.refresh()
        self.root.after(1000, self.tick)

    def export(self):
        from tkinter import filedialog, messagebox
        path = filedialog.asksaveasfilename(parent=self.root, defaultextension='.json',
                                          initialfile='zebra-v100.json', filetypes=[('JSON', '*.json')])
        if path:
            try:
                Path(path).write_text(encode(self.report)+'\n', encoding='utf-8')
            except OSError as exc:
                messagebox.showerror(TITLE, str(exc), parent=self.root)


def run(args):
    if args.cmd == 'gui' and (os.getenv('DISPLAY') or os.getenv('WAYLAND_DISPLAY')):
        try:
            import tkinter as tk
            from tkinter import ttk
        except ImportError:
            print('Tk unavailable; text mode.', file=sys.stderr)
        else:
            try:
                root = tk.Tk()
            except tk.TclError:
                print('Display unavailable; text mode.', file=sys.stderr)
            else:
                Inspector(root, tk, ttk, args.sysroot)
                root.mainloop()
                return 0
    report = collect(args.sysroot)
    print(encode(report) if getattr(args, 'json', False) else summary(report))
    return 0


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('cmd', choices=('info', 'gui'), nargs='?', default='info')
    D['arguments'](parser)
    raise SystemExit(run(parser.parse_args()))
