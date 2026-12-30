#!/usr/bin/python3 -I
"""Read-only Linux GV100 preflight. No driver loading, commands or ROM access."""
import argparse
import json
import re
import struct
from pathlib import Path

BDF = re.compile(r'[0-9a-f]{4}:[0-9a-f]{2}:[0-9a-f]{2}\.[0-7]')
MODELS = {'1db1': 'SXM2-16GB', '1db3': 'FHHL-16GB', '1db4': 'PCIe-16GB',
          '1db5': 'SXM2-32GB', '1db6': 'PCIe-32GB', '1db7': 'DGXS/FHHL',
          '1db8': 'SXM3-32GB', '1df6': 'V100S-32GB', '1dba': 'Quadro-32GB'}
LEVELS = ('PASS', 'WARN', 'FAIL')
BIOS = {
    'asus': 'ASUS: Advanced -> PCI Subsystem Settings -> Above 4G Decoding = Enabled',
    'supermicro': ('Supermicro: Advanced -> PCIe/PCI/PnP -> Above 4G Decoding = Enabled; '
                   'MMIOH Base = 256G/512G and MMIO High Granularity Size depend on RAM, BARs and address width'),
    'msi': 'MSI: Settings -> Advanced -> PCIe/PCI Subsystem Settings -> Above 4G memory = Enabled',
    'gigabyte': 'Gigabyte: Settings -> IO Ports -> Above 4G Decoding = Enabled',
    'asrock': 'ASRock: Advanced -> Chipset Configuration -> Above 4G Decoding = Enabled',
    'dell': 'Dell: System BIOS -> Integrated Devices -> Memory Mapped I/O above 4 GB = Enabled',
    'hpe': 'HPE: System Configuration -> BIOS/Platform Configuration (RBSU) -> PCIe Device Configuration; 64-bit MMIO required',
}
PT_HINT = ('Large BAR1 requires a compatible DMA domain. iommu=pt (iommu.passthrough=1) changes '
           'the default domain and can weaken VM/VFIO isolation.')


class Snapshot:
    """Resolve sysfs links within a trusted, stationary tree; never fall back to host data."""
    def __init__(self, path):
        self.root = Path(path).resolve()

    def resolve(self, path):
        resolved = (self.root / path).resolve()
        if not resolved.is_relative_to(self.root):
            raise ValueError('link outside snapshot')
        return resolved

    def exists(self, path):
        try:
            return self.resolve(path).exists()
        except (ValueError, RuntimeError, OSError):
            return False

    def entries(self, path, pattern='*'):
        try:
            return sorted(self.resolve(path).glob(pattern))
        except (ValueError, RuntimeError, OSError):
            return []

    def read(self, path, size=16384):
        try:
            file = self.resolve(path)
            if file.is_file():
                with file.open('rb', buffering=0) as stream:
                    return stream.read(size)
        except (ValueError, RuntimeError, OSError):
            pass
        return b''

    def text(self, path):
        return self.read(path).decode('utf-8', 'replace').strip()

    def target(self, path):
        try:
            link = self.resolve(path.parent) / path.name
            return self.resolve(link).name if link.is_symlink() else ''
        except (ValueError, RuntimeError, OSError):
            return ''


def bios_hint(dmi):
    for key in ('board_vendor', 'sys_vendor'):
        vendor = re.sub('[^a-z]', '', dmi[key].lower())
        if vendor.startswith('microstar'):
            return BIOS['msi']
        if vendor.startswith(('hewlettpackard', 'hp')):
            return BIOS['hpe']
        for name, hint in BIOS.items():
            if vendor.startswith(name):
                return hint
    return 'Requires Above 4G Decoding / 64-bit MMIO in UEFI'


def number(value):
    try:
        return int(value) if len(value) <= 18 else None
    except ValueError:
        return None


def resource(lines, index):
    if index < len(lines):
        fields = lines[index].split()
        if len(fields) == 3 and all(re.fullmatch(r'(?:0[xX])?[0-9a-fA-F]{1,16}', s) for s in fields):
            return tuple(int(s, 16) for s in fields)
    return None


def check_bars(fs, dev, model, hint, add):
    lines = fs.text(dev/'resource').splitlines()
    for index in (0, 1):
        bar = resource(lines, index)
        key = 'BAR' + str(index)
        if bar is None:
            add(key, 'WARN', 'PCI resource unavailable or malformed.')
            continue
        start, end, flags = bar
        size = end - start + 1
        # Linux IORESOURCE_DISABLED / UNSET: end may still encode a requested size.
        if not start or size <= 0 or flags & 0x30000000 or not flags & 0x200:
            add(key, 'FAIL', f'Unassigned/disabled memory resource (0 B; {start:#x}..{end:#x}). '
                f'Full BAR1 requires 64-bit MMIO / Above 4G. {hint}.')
            continue
        desc = f'{size / (1 << 30):g} GiB' if size >= 1 << 30 else f'{size / (1 << 20):g} MiB'
        desc += f' at {start:#x}'
        if index:
            minimum = 32 if '32GB' in model else 16
            if size < minimum << 30 or start < 1 << 32 or size & (size - 1):
                add(key, 'WARN', f'{desc}; expected >= {minimum} GiB above 4G for full coverage. '
                    f'Partial aperture may limit P2P, not proof of bad VRAM. {hint}.')
                continue
        add(key, 'PASS', desc)
    rom = resource(lines, 6)
    exposed = fs.exists(dev/'rom') or (rom and rom[2] & 0x200 and rom[1] > rom[0])
    add('rom', 'PASS' if exposed else 'WARN',
        'Expansion ROM resource exposed; contents not read.' if exposed else
        'No Expansion ROM resource visible. Not proof of a blank InfoROM.')
    status = fs.text(dev/'nvidia_rs_zebra').split()
    if (len(status) == 5 and status[1] in ('HEALTHY', 'CACHED', 'CALIBRATED')
            and re.fullmatch('[A-Za-z0-9_-]{6,20}', status[0])):
        add('identity', 'PASS', 'Zebra reports a passport key; its origin is not independently verified.')
    else:
        add('identity', 'WARN', 'No valid Zebra identity exported (normal before binding). '
            'InfoROM/OBD and ECID status unknown.')


def acs_control(config):
    """Walk PCIe extended capabilities. None = unknown; 0 = no active standard redirect."""
    offset = 0x100
    seen = set()
    while offset:
        if offset in seen or offset < 0x100 or offset % 4 or offset + 4 > len(config):
            return None
        seen.add(offset)
        header, = struct.unpack_from('<I', config, offset)
        if header == 0xffffffff:
            return None
        if header & 0xffff == 0x0d:  # PCI_EXT_CAP_ID_ACS, control is at +6, not +4
            if offset + 8 > len(config):
                return None
            control, = struct.unpack_from('<H', config, offset + 6)
            return control if control != 0xffff else None
        offset = header >> 20
    return 0


def generation(speed):
    match = re.fullmatch(r'(\d+(?:\.\d+)?) GT/s(?: PCIe)?', speed)
    if match:
        return {2.5: 1, 5: 2, 8: 3, 16: 4, 32: 5, 64: 6, 128: 7}.get(float(match[1]))


VERSION = '1.1.1'


def link_loss(fs, dev):
    """Return positive evidence only; never confuse missing width with zero."""
    try:
        dev = fs.resolve(dev)
    except (OSError, ValueError, RuntimeError):
        return None
    for node in reversed((dev, *dev.parents)):
        if not BDF.fullmatch(node.name) or not node.is_relative_to(fs.root):
            continue
        if (fs.text(node/'power_state').startswith('D3') or
                fs.text(node/'power/runtime_status') in ('suspended', 'suspending', 'resuming')):
            return None
        width = fs.text(node/'current_link_width').lower()
        if width in ('0', 'x0', 'width x0'):
            return f'{node.name} Width x0'
        if (width in ('0xffffffff', '4294967295') or
                fs.read(node/'config', 4) == bytes([255])*4 or
                fs.text(node/'device').lower() == '0xffffffff'):
            return f'{node.name} PCI config 0xffffffff'
    return None


def check_path(fs, dev, add):
    for node in (dev, *dev.parents):
        if node == fs.root:
            break
        if not BDF.fullmatch(node.name):
            continue
        label = node.name
        if node != dev:
            vendor = fs.text(node/'vendor').lower()
            chip = fs.text(node/'device').lower().removeprefix('0x')
            if vendor in ('0x10b5', '0x14e4', '0x1000'):
                # Broadcom also uses LSI vendor IDs. Do not infer a particular
                # switch model solely from a shared vendor or lane count.
                model = {'8747': 'PEX8747', '8749': 'PEX8749', 'c030': 'PEX88048'}.get(chip)
                label += f' PLX/Broadcom {model or "bridge"} [{vendor}:{chip}]'
            control = acs_control(fs.read(node/'config', 4096))
            if control is None:
                add('acs', 'WARN', label + ': ACS unknown; extended PCI config unreadable or malformed.')
            elif control & 0x2c:  # request/completion redirect or P2P egress control
                add('acs', 'WARN', f'{label}: ACSCtl={control:#x} redirect/egress policy may prevent direct P2P. '
                    'Routing depends on bridge and isolation policy.')
            else:
                add('acs', 'PASS', label + ': no standard ACS redirect/egress control observed.')
        width = number(fs.text(node/'current_link_width'))
        maximum = number(fs.text(node/'max_link_width'))
        gen = generation(fs.text(node/'current_link_speed'))
        top = generation(fs.text(node/'max_link_speed'))
        desc = f'{label}: Gen{gen or "?"} x{width or "?"} / max Gen{top or "?"} x{maximum or "?"}'
        if not gen or not top or not width or not maximum or not 0 < width <= maximum <= 32 or gen > top:
            add('link', 'WARN', desc + '; incomplete or inconsistent PCIe link data.')
        elif width < maximum or width < 8 or gen < top or gen < 3:
            add('link', 'WARN', desc + '; below nominal link limits; idle and peer limits are possible.')
        else:
            add('link', 'PASS', desc)


def check_thermal(fs, dev, model, add):
    sensors = fs.entries(dev/'hwmon', 'hwmon*')
    if not sensors:
        sensors = [h for h in fs.entries('sys/class/hwmon', 'hwmon*') if fs.target(h/'device') == dev.name]
    found = False
    for h in sensors:
        temp = number(fs.text(h/'temp1_input'))
        if temp is None or not 0 < temp <= 150000:
            continue
        found = True
        high = number(fs.text(h/'temp1_max'))
        crit = number(fs.text(h/'temp1_crit'))
        warn = min(80000, high) if high and high > 0 else 80000
        stop = min(90000, crit) if crit and crit > 0 else 90000
        level = 'FAIL' if temp >= stop else 'WARN' if temp >= warn else 'PASS'
        add('temperature', level, f'{temp/1000:g} °C (doctor warn/stop {warn/1000:g}/{stop/1000:g} °C).')
    if not found:
        add('temperature', 'WARN', 'No valid hwmon temperature.')
    power = [number(fs.text(h/name)) for h in sensors for name in ('power1_input', 'power1_average')]
    watts = next((p for p in power if p and p > 0), None)
    if watts:
        level = 'WARN' if 'SXM2' in model and watts > 300000000 else 'PASS'
        add('power', level, f'hwmon reports {watts/1000000:g} W; not proof of regulation.')
    elif 'SXM2' in model:
        add('power', 'WARN', 'No hwmon power reading; INA3221/PMGR status unknown. '
            'Open-loop does not enforce 300 W.')


def check_binding(fs, dev, chip, add):
    owner = fs.target(dev/'driver')
    override = fs.text(dev/'driver_override')
    if override not in ('', '(null)') and not (override == owner == 'nvidia_rs'):
        add('override', 'FAIL', 'PCI driver_override present. Ownership and VFIO policy unresolved.')
    if owner == 'nouveau':
        add('driver', 'FAIL', 'nouveau owns GV100. Exclusive binding unavailable.')
    elif owner not in ('', 'nvidia', 'nvidia_rs') or fs.text(dev/'boot_vga') == '1':
        add('driver', 'FAIL', f'{owner or "unbound"}: foreign owner or boot display. Headless GPU required.')
    else:
        add('driver', 'PASS', owner or 'unbound')
    if fs.text(dev/'class').startswith('0x0302'):
        rule = '99-zebra-v100-headless.rules'
        paths = [Path(base)/'udev/rules.d'/rule for base in ('etc', 'run', 'usr/lib', 'lib')]
        text = next((fs.text(p) for p in paths if fs.exists(p)), '')
        protected = any('SUBSYSTEM=="drm"' in line and '0x'+chip in line and 'seat-zebra' in line
                        and 'mutter-device-ignore' in line for line in text.splitlines()
                        if not line.lstrip().startswith('#'))
        seat0 = False
        for card in fs.entries(dev/'drm', 'card[0-9]*'):
            major_minor = fs.text(card/'dev')
            if re.fullmatch(r'\d+:\d+', major_minor):
                state = fs.text('run/udev/data/c'+major_minor).splitlines()
                seat0 |= 'E:ID_SEAT=seat0' in state or ('G:seat' in state and 'E:ID_SEAT=seat-zebra' not in state)
        if seat0 or not protected:
            add('headless', 'WARN', ('DRM on seat0' if seat0 else 'Missing or incomplete '+rule) +
                '; GDM/Mutter may hold the card.')
        else:
            add('headless', 'PASS', 'Headless rule present; GDM/Mutter clients not enumerated.')


def check_iommu(fs, cards, add):
    args = fs.text('proc/cmdline').split()
    groups = fs.entries('sys/kernel/iommu_groups', '[0-9]*')
    pt = 'iommu=pt' in args or 'iommu.passthrough=1' in args
    strict = 'iommu.strict=1' in args or any('strict' in arg.split('=', 1)[1].split(',')
                                            for arg in args if arg.startswith(('intel_iommu=', 'amd_iommu=')))
    types = set()
    for card in cards:
        group = card/'iommu_group'
        domain = fs.text(group/'type')
        if not domain and not fs.exists(group):
            domain = next((fs.text(g/'type') for g in groups if fs.exists(g/'devices'/card.name)), '')
        types.add(domain or 'unknown')
    desc = f'{len(groups)} IOMMU groups; GV100 domains: {", ".join(sorted(types)) or "unknown"}. '
    # Strict invalidation is not the same as a translating DMA domain.
    if types - {'DMA', 'DMA-FQ', 'identity', 'unknown'}:
        add('iommu', 'WARN', desc + 'Group ownership and VM isolation not established.')
    elif types & {'DMA', 'DMA-FQ'} and pt:
        add('iommu', 'WARN', desc + 'Passthrough requested but translation reported.')
    elif types & {'DMA', 'DMA-FQ'} or (groups and not pt and types != {'identity'}):
        add('iommu', 'WARN', desc + ('Strict invalidation requested. ' if strict else '') + PT_HINT)
    elif types == {'identity'} or (pt and groups):
        add('iommu', 'PASS', desc + ('Passthrough requested.' if pt else 'Identity mappings.'))
    else:
        add('iommu', 'WARN', desc + 'No active groups confirmed. VT-d/AMD-Vi status unknown.')


def check_host(fs, add):
    variables = fs.entries('sys/firmware/efi/efivars', 'SecureBoot-*')
    raw = fs.read(variables[0], 6) if len(variables) == 1 else b''
    if len(raw) != 5 or raw[4] not in (0, 1):
        add('secure_boot', 'WARN', 'Secure Boot unknown (legacy boot, restricted or missing efivars).')
    elif raw[4]:
        add('secure_boot', 'WARN', 'Secure Boot enabled: signed DKMS module and trusted key (MOK) required.')
    else:
        add('secure_boot', 'PASS', 'Secure Boot disabled.')
    release = fs.text('proc/sys/kernel/osrelease')
    headers = re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.+_~-]*', release) and fs.exists(f'lib/modules/{release}/build/Makefile')
    add('headers', 'PASS' if headers else 'WARN', 'Kernel build tree for '+release if headers else
        'No matching kernel build tree confirmed. linux-headers or kernel-devel required.')
    dkms = any(fs.exists(p+'/dkms') for p in ('usr/sbin', 'usr/bin', 'sbin', 'bin'))
    add('dkms', 'PASS' if dkms else 'WARN', 'DKMS path present.' if dkms else 'DKMS missing.')
    if fs.exists('sys/module/nouveau'):
        add('nouveau', 'WARN', 'nouveau loaded; exclusive binding not confirmed.')
    if fs.exists('sys/module/nvidia') and fs.target(fs.root/'sys/module/nvidia') != 'nvidia_rs':
        version = fs.text('sys/module/nvidia/version')
        if version and version != '580.178.04':
            add('nvidia', 'FAIL', f'Loaded nvidia.ko {version}; 580.178.04 required.')
        elif version:
            add('nvidia', 'PASS', 'Loaded nvidia.ko matches 580.178.04.')
        else:
            add('nvidia', 'WARN', 'Loaded nvidia.ko version unavailable; 580.178.04 required.')


def diagnose(sysroot='/') -> dict:
    fs = Snapshot(sysroot)
    dmi = {key: ''.join(c for c in fs.text('sys/class/dmi/id/'+key) if c.isprintable())[:128]
           for key in ('sys_vendor', 'board_vendor', 'board_name', 'bios_version')}
    checks, cards, other = [], [], []

    def add(check, status, message, bdf=None):
        checks.append(dict(check=check, status=status, bdf=bdf, message=message))

    check_host(fs, add)
    for path in fs.entries('sys/bus/pci/devices'):
        if not BDF.fullmatch(path.name) or fs.text(path/'vendor').lower() != '0x10de':
            continue
        chip = fs.text(path/'device').lower().removeprefix('0x')
        cls = fs.text(path/'class').lower()
        if cls and not cls.startswith('0x03'):
            continue
        if chip not in MODELS:
            other.append(path.name)
            continue
        try:
            dev = fs.resolve(path)
        except (ValueError, RuntimeError, OSError):
            add('inventory', 'WARN', 'PCI path changed while reading.', path.name)
            continue
        cards.append(dev)
        model = MODELS[chip]

        def report(check, status, message):
            add(check, status, message, path.name)

        report('gpu', 'PASS', f'GV100 {model} (10de:{chip})')
        loss = link_loss(fs, dev)
        if loss:
            report('link', 'FAIL', 'PCIE_LINK_DOWN: '+loss+'; check power, slot and upstream port.')
            checks[-1].update(pcie_state='PCIE_LINK_DOWN', reason=loss)
            continue
        check_bars(fs, dev, model, bios_hint(dmi), report)
        check_path(fs, dev, report)
        check_thermal(fs, dev, model, report)
        check_binding(fs, dev, chip, report)
    if not cards:
        add('inventory', 'FAIL', 'No supported GV100 visible in PCI inventory.')
    elif len(cards) > 16:
        add('inventory', 'FAIL', 'More than 16 GV100 devices; packaged cluster limit exceeded.')
    if other:
        add('hybrid', 'PASS', 'Other NVIDIA display functions: '+', '.join(other)+'; hybrid namespace required.')
    check_iommu(fs, cards, add)
    status = max((item['status'] for item in checks), key=LEVELS.index)
    return dict(version=VERSION, status=status, dmi=dmi, gpus=[d.name for d in cards], other_nvidia=other, checks=checks)


def arguments(parser):
    parser.add_argument('--json', action='store_true', help='emit one JSON report')
    parser.add_argument('--sysroot', type=Path, default=Path('/'), help='trusted Linux filesystem snapshot')


def run(args):
    result = diagnose(args.sysroot)
    if args.json:
        print(json.dumps(result, sort_keys=True))
    else:
        print('Zebra V100 doctor | read only |', result['status'])
        print('DMI:', ' | '.join(k+'='+(v or '?') for k, v in result['dmi'].items()))
        for item in result['checks']:
            message = ''.join(c if c.isprintable() else '?' for c in item['message'])
            print(f"{item['status']:4} {item['bdf'] or 'host':12} {item['check']}: {message}")
    return int(result['status'] == 'FAIL')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    arguments(parser)
    raise SystemExit(run(parser.parse_args()))
