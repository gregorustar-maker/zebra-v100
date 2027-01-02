#!/usr/bin/env bash
set -eo pipefail
umask 022
dry=0 yes=0 offline=0 allow=0 upgrade=0
for arg in "$@"; do
    case $arg in
        --dry-run) dry=1;; --yes|-y) yes=1;; --offline) offline=1;; --allow-gui-restart) allow=1;;
        --upgrade) upgrade=1;;
        *) printf 'usage: sudo ./install.sh [--upgrade] [--dry-run] [--yes|-y] [--offline] [--allow-gui-restart]\n' >&2; exit 2;;
    esac
done
root=$(cd "$(dirname "$0")" && pwd -P)
[[ ! -f $root/bin/zebra-v100 ]] || root=$(dirname "$root")
cd "$root"
name=zebra-v100 ver=1.2.0 release=580.178.04
rule=/etc/udev/rules.d/99-zebra-v100-headless.rules
phase() { printf '[%s] %s\n' "$(date -u +%FT%T.%3NZ)" "$*"; }
k=$(uname -r)
source_dir=/usr/src/$name-$ver
store=/var/lib/$name
bin=/usr/local/bin/$name
desktop=/usr/share/applications/zebra-v100-inspector.desktop
unit=/etc/systemd/system/$name.service
fw=/lib/firmware/nvidia-rs/$release/gv100.fw
prebuilt=$root/prebuilt/$k/nvidia_rs.ko
black=/etc/modprobe.d/zebra-v100-blacklist-nouveau.conf
cache=/var/cache/$name
file=NVIDIA-Linux-x86_64-$release.run
url=https://us.download.nvidia.com/XFree86/Linux-x86_64/$release/$file
log=/var/log/zebra-v100-install.log
fatal() { printf 'Zebra V100: %s\n' "$*" >&2; exit 1; }
has() { command -v "$1" >/dev/null 2>&1; }
first() { local f; for f; do if [[ -f $f ]]; then printf '%s' "$f"; return; fi; done; return 0; }
if ((EUID==0)); then
    export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin HOME=/root
    unset RUSTUP_HOME CARGO_HOME RUSTUP_TOOLCHAIN PYTHONPATH PYTHONHOME
fi
export RUSTUP_AUTO_INSTALL=0 CARGO_NET_OFFLINE=true PYTHONDONTWRITEBYTECODE=1
shopt -s nullglob
if [[ -f $store/installed || -x $bin ]] || compgen -G "/var/lib/dkms/$name/[0-9]*" >/dev/null; then upgrade=1; fi
# Inventory only. Never invoke nvidia-smi (it can load a driver) or rustup proxies here.
ID=unknown ID_LIKE=''
if [[ -f /etc/os-release ]]; then . /etc/os-release; fi
pm=unsupported header=linux-headers-$k elf=libelf-dev py=python3 udev=udev
case "$ID $ID_LIKE" in
    *ubuntu*|*debian*|*proxmox*) pm=apt-get;;
    *fedora*|*rhel*|*rocky*|*alma*|*centos*) pm=dnf; header=kernel-devel-$k; elf=elfutils-libelf-devel; udev=systemd-udev;;
    *arch*) pm=pacman; header=linux-headers; py=python; elf=libelf; udev=systemd
        if [[ -f /lib/modules/$k/pkgbase ]]; then header=$(</lib/modules/"$k"/pkgbase)-headers; elif [[ $k == *-lts ]]; then header=linux-lts-headers; fi;;
esac
if [[ $k == *-pve ]]; then ID=proxmox; pm=apt-get; header=proxmox-headers-$k; fi
missing=()
if ((!offline)) && ! python3 -IB -c 'import tkinter' 2>/dev/null; then
    case $pm in dnf) missing+=(python3-tkinter);; apt-get) missing+=(python3-tk);; pacman) missing+=(tk);; esac
fi
[[ -f /lib/modules/$k/build/Makefile ]] || missing+=("$header")
[[ -f /usr/include/libelf.h ]] || missing+=("$elf")
for cmd in dkms make zstd curl python3 fuser udevadm modprobe ld tar; do
    has "$cmd" && continue
    case $cmd in python3) missing+=("$py");; fuser) missing+=(psmisc);; udevadm) missing+=("$udev");; modprobe) missing+=(kmod);; ld) missing+=(binutils);; *) missing+=("$cmd");; esac
done
if grep -qs '^CONFIG_CC_IS_CLANG=y' /lib/modules/"$k"/build/.config /boot/config-"$k"; then
    has clang && has ld.lld && has llvm-ar || missing+=(clang lld llvm)
else has gcc || missing+=(gcc); fi
mode=dedicated count=0 gui=0 dm=0
for d in /sys/bus/pci/devices/*; do
    [[ $(<"$d/vendor") == 0x10de && $(<"$d/class") == 0x03* ]] || continue
    case $(<"$d/device") in 0x1db[1345678a]|0x1df6) count=$((count+1));; *) mode=hybrid;; esac
done
if has python3; then
    inventory=$(python3 -IB -c 'import runpy; c,m=runpy.run_path("packaging/bin/zebra-v100")["discover"](); print(len(c),m)' 2>/dev/null || true)
    if [[ -n $inventory ]]; then read -r count mode <<<"$inventory"; fi
fi
display_state() {
    local status
    dm=0 gui=0
    for status in /sys/class/drm/card*/status; do [[ $(<"$status") != connected ]] || gui=1; done
    if systemctl is-active --quiet display-manager.service 2>/dev/null; then dm=1; gui=1; fi
}
display_state
nouveau=0 block=1
[[ ! -d /sys/module/nouveau ]] || nouveau=1
if modprobe -c 2>/dev/null | grep -E '^blacklist[[:space:]]+nouveau([[:space:]]|$)' >/dev/null; then block=$nouveau; fi
loaded='' disk=$(modinfo -F version nvidia 2>/dev/null || true)
[[ ! -f /sys/module/nvidia/version ]] || loaded=$(</sys/module/nvidia/version)
conflict=0 remove=()
for v in "$loaded" "$disk"; do [[ -z $v || $v == "$release" ]] || conflict=1; done
packages() {
    case $pm in
        apt-get) dpkg-query -W -f='${db:Status-Abbrev} ${Package} ${Version}\n' | awk '$1=="ii" {print $2,$3}';;
        dnf) rpm -qa --qf '%{NAME} %{VERSION}\n';;
        pacman) pacman -Q;;
    esac
}
while read -r p v; do
    # RPM Fusion can retain kmods for fallback kernels at different versions.
    # They do not describe the active ABI and must never be removed here.
    if [[ $pm == dnf && $p == kmod-nvidia-[0-9]* && $p != kmod-nvidia-"$k" ]]; then continue; fi
    [[ $p =~ ^(nvidia($|-open|-lts|-dkms|-driver|-kernel|-utils|-compute-utils|-headless|-modules)|libnvidia-|libcuda1|xorg-x11-drv-nvidia|xserver-xorg-video-nvidia|akmod-nvidia|kmod-nvidia|linux-(modules|objects)-nvidia-) ]] || continue
    v=${v#*:}
    if [[ $v =~ ^[0-9]{3}\.[0-9]+(\.[0-9]+)? && ${BASH_REMATCH[0]} != "$release" ]]; then conflict=1; remove+=("$p"); fi
done < <(packages 2>/dev/null || true)
run=$(first "${RUN_FILE:-}" "$root/$file" "$cache/$file" "/var/cache/$file")
obj=$(first "$root/nv-kernel.o_binary" "$root/target/stock-$release/nv-kernel.o_binary" /usr/src/*nvidia*580*/{kernel/,}nvidia/nv-kernel.o_binary /var/lib/dkms/nvidia/580*/source/nvidia/nv-kernel.o_binary /usr/lib/nvidia*/580*/nv-kernel.o_binary)
pack=$(first "$fw" "$root/gv100.fw")
cuda=$(first /usr/{lib,lib64,lib/*,local/lib}/libcuda.so."$release")
smi=$(command -v nvidia-smi || true)
vendor=$conflict
[[ -n $cuda && -n $smi ]] || vendor=1
flags=(--silent --accept-license)
if [[ $mode == hybrid ]]; then
    flags+=(--dkms); [[ $disk == "$release" ]] || vendor=1
else flags+=(--no-kernel-modules --no-drm --no-nouveau-check); fi
rust=missing target=x86_64-unknown-none tc=$store/toolchain
dirs=("$tc/rustup/toolchains/1.100.0-x86_64-unknown-linux-gnu/bin")
if ((offline || upgrade)); then dirs+=(/usr/bin /usr/local/bin /root/.rustup/toolchains/*-x86_64-unknown-linux-gnu/bin); fi
for dir in "${dirs[@]}"; do
    [[ -x $dir/rustc && -x $dir/cargo ]] || continue
    version=$("$dir/rustc" --version 2>/dev/null || true)
    [[ $version =~ ^rustc\ ([0-9]+)\.([0-9]+) ]] || continue
    (( BASH_REMATCH[1]>1 || (BASH_REMATCH[1]==1 && BASH_REMATCH[2]>=100) )) || continue
    libdir=$("$dir/rustc" --target "$target" --print target-libdir 2>/dev/null || true)
    [[ -n $libdir ]] && compgen -G "$libdir/libcore-*.rlib" >/dev/null || continue
    rust=$dir; break
done
fetch=0
if [[ -z $run ]] && ((vendor || !offline)); then fetch=1; fi
risk=$((gui && (conflict || nouveau || vendor)))
((!dry)) || printf 'DRY RUN — no changes\n'
printf '%s\n' "Zebra $ver AUDIT: $ID ($pm) kernel=$k mode=$mode GV100=$count GUI=$gui display-manager=$dm" \
 "nouveau=$nouveau NVIDIA loaded=${loaded:-none} disk=${disk:-none} conflict=$conflict" \
 "Rust >=1.100.0 + $target: $rust; missing packages: ${missing[*]:-none}" \
 "gv100.fw=${pack:-missing} nv-kernel.o_binary=${obj:-missing} .run=${run:-missing}" \
 "nvidia-smi=${smi:-missing} libcuda.so.$release=${cuda:-missing}" "PLAN (offline=$offline)"
if ((upgrade)); then
    risk=0
    printf '%s\n' 'UPGRADE: preserve .zmap, profiles, cache, toolchain and NVIDIA stack.' \
      'Backup and build DKMS first. Reload only an idle managed cluster; otherwise update on disk.'
elif ((offline)); then
    printf '%s\n' 'OFFLINE: no network or dependency installation; require local inputs, matching driver/userspace and no active nouveau.'
else
    ((${#missing[@]}==0)) || printf '%s install: %s\n' "$pm" "${missing[*]}"
    [[ $rust != missing ]] || printf 'Install isolated Rust 1.100.0 via https://sh.rustup.rs + %s in %s\n' "$target" "$tc"
    ((!fetch)) || printf 'Download %s to %s\n' "$url" "$cache"
    ((!block)) || printf 'Blacklist nouveau (%s), rebuild initramfs; try unloading if active.\n' "$black"
    if ((conflict)); then printf 'Unload NVIDIA modules; remove: %s; log %s\n' "${remove[*]:-nvidia-uninstall -s}" "$log"; fi
    if ((risk && dm)); then printf 'Stop display-manager.service; attempt restart on exit.\n'; fi
    ((!vendor)) || printf 'Execute NVIDIA %s (accept license): %s\n' "$release" "${flags[*]}"
fi
if ((!upgrade)); then
printf '%s\n' 'Verify kernel object SHA-256 for .run (not the whole installer); extract/verify gv100.fw.' \
 'Build Zebra DKMS or install prebuilt; enable/start zebra-v100.service. First scan overwrites VRAM. Check Above 4G and IOMMU.'
if ((risk)); then printf '\n*** WARNING: LIVE GUI — replacing driver may stop the graphical session and require reboot. Save work! ***\n\n' >&2; fi
if ((offline)) && { ((${#missing[@]} || vendor || nouveau)) || [[ $rust == missing || -z $run && -z $pack ]]; }; then
    printf 'OFFLINE BLOCKED: provision dependencies, Rust target, local .run or gv100.fw, matching NVIDIA stack; unload nouveau first.\n' >&2
    if ((!dry)); then
        if ((!yes)) && [[ ! -t 0 ]]; then printf 'No TTY: pass --yes once prerequisites are ready.\n' >&2; fi
        exit 1
    fi
fi
printf '%s\n' 'Install compute-only headless udev rule. Pause active GPU pollers during PCI handover.' 'Cold qualification may select open-loop PMGR omission: power limits are not guaranteed.'
fi
((!dry)) || exit 0
if ((!yes)) && [[ ! -t 0 ]]; then fatal 'no TTY: pass --yes after reviewing --dry-run'; fi
confirm() { local answer; read -r -p "$1" answer && [[ $answer == y || $answer == Y ]] || fatal 'cancelled'; }
if ((risk && !allow)); then
    [[ -t 0 ]] || fatal 'live GUI: --allow-gui-restart required even with --yes'
    confirm 'Stop graphical session and risk reboot? [y/N] '
fi
((yes)) || confirm 'Proceed with automated setup? [y/N] '
[[ $(uname -sm) == 'Linux x86_64' && $EUID == 0 ]] || fatal 'run sudo ./install.sh on Linux x86_64'
[[ -d /run/systemd/system ]] || fatal 'requires systemd as PID 1'
exec 9>/run/zebra-v100-install.lock
flock -n 9 || fatal 'another installer is running'
stage_source() {
    python3 -I packaging/stage.py "$source_dir"
    # DKMS may source its config in a subshell. Pass compiler paths to make itself.
    printf 'ZEBRA_RUST=%s\n' "$rust" >>"$source_dir/dkms.conf"
    printf '%s\n' 'MAKE[0]="${MAKE[0]} RUSTC=$ZEBRA_RUST/rustc CARGO=$ZEBRA_RUST/cargo PATH=$ZEBRA_RUST:$PATH CARGO_NET_OFFLINE=true"' \
      'CLEAN="${CLEAN} RUSTC=$ZEBRA_RUST/rustc CARGO=$ZEBRA_RUST/cargo PATH=$ZEBRA_RUST:$PATH"' >>"$source_dir/dkms.conf"
}
publish_file() {
    local tmp
    tmp=$(mktemp "$3.XXXXXXXX")
    install -m"$1" "$2" "$tmp" && mv -fT -- "$tmp" "$3" || { rm -f -- "$tmp"; fatal "cannot publish $3"; }
}
install_tools() {
    local lib=/usr/local/lib/zebra-v100 helper
    mkdir -p "$lib" "${desktop%/*}"
    publish_file 644 tools/rmapi_namespace_launcher.py "$lib/rmapi_namespace_launcher.py"
    phase inspector
    for helper in qualify.py zebra_inspector.py zebra_doctor.py zmap_tools.py; do
        publish_file 644 "packaging/$helper" "$lib/$helper"
    done
    publish_file 755 packaging/bin/zebra-v100 "$bin"
    [[ -L $bin-inspector ]] || ln -s zebra-v100 "$bin-inspector"
    publish_file 644 packaging/zebra-v100-inspector.desktop "$desktop"
    sha256sum "$desktop" >"$store/desktop.sha256"
    phase service-setup
    publish_file 644 packaging/zebra-v100.service "$unit"
    systemctl daemon-reload
}
if ((upgrade)); then
    . packaging/upgrade.sh
    upgrade_zebra
    exit 0
fi
[[ $pm != unsupported && $count -ge 1 && $count -le 16 ]] || fatal 'unsupported distribution or no eligible GV100'
[[ ! -e /sys/module/nvidia_rs && ! -e /run/zebra-v100.json ]] || fatal 'active nvidia_rs; stop it first'
[[ ! -e $store/installing && ! -e $store/installed && ! -e $source_dir && ! -e $unit && ! -e $bin && ! -e /etc/modprobe.d/zebra-v100.conf && ! -e /usr/local/lib/zebra-v100 ]] || fatal 'incomplete installation or conflicting files; inspect before proceeding'
if modinfo -n nvidia_rs >/dev/null 2>&1; then fatal 'foreign nvidia_rs module installed; will not overwrite it'; fi
[[ ! -L $fw && ! -L $black && ! -L $rule && ! -e $rule && ! -e $desktop && ! -L $desktop && ! -e $bin-inspector && ! -L $bin-inspector ]] || fatal 'unexpected configuration file or symlink'
if [[ $mode == hybrid ]] && ((vendor || conflict || nouveau)); then fatal 'Preserving hybrid host: provision matching NVIDIA driver and userspace first'; fi
if ((conflict && !${#remove[@]})); then has nvidia-uninstall || fatal 'no safe driver removal method'; fi
exec > >(tee -a "$log") 2>&1
printf 'Zebra %s for %s: %s\n' "$ver" "$k" "$mode"
phase dependencies
if ((!offline && ${#missing[@]})); then
    case $pm in
        apt-get) apt-get update; DEBIAN_FRONTEND=noninteractive apt-get install -y --no-remove "${missing[@]}";;
        dnf) dnf -y install "${missing[@]}";;
        pacman) pacman -S --needed --noconfirm "${missing[@]}";;
    esac
fi
python3 -c 'import sys;sys.exit(sys.version_info < (3,9))' || fatal 'Python >= 3.9 is required'
for tool in systemctl modinfo depmod modprobe rmmod fuser udevadm tar sha256sum make dkms zstd; do has "$tool" || fatal "missing $tool"; done
[[ -f /lib/modules/$k/build/Makefile ]] || fatal "missing headers for $k"
python3 -I packaging/bin/zebra-v100 status --dry-run
python3 -IB - "$mode" <<'PY'
from pathlib import Path
import runpy, sys
cards,mode=runpy.run_path('packaging/bin/zebra-v100')['discover']()
if mode != sys.argv[1]: raise SystemExit('PCI mode changed: review a new plan')
if not 1<=len(cards)<=16: raise SystemExit('Need 1..16 eligible non-display GV100 cards')
cmd=Path('/proc/cmdline').read_text().split()
if not {'iommu=pt','iommu.passthrough=1'}.intersection(cmd):
    print('Warning: strict IOMMU may restrict a 32 GiB BAR1. Check passthrough policy (iommu=pt); do not disable isolation on a VM host.')
if len(cards)>1 and 'pci=realloc' not in cmd:
    print('Multi-GPU: enable Above 4G Decoding in BIOS. If BAR assignment fails, consider pci=realloc.')
for d in cards:
    row=(d/'resource').read_text().splitlines()[1].split()
    if not int(row[0],16): raise SystemExit(f'{d.name}: unassigned BAR1; check Above 4G / pci=realloc')
PY
work=$(mktemp -d /var/tmp/zebra-v100.XXXXXXXX)
stopped=0
cleanup() {
    rm -rf -- "$work"
    if ((stopped)); then systemctl start display-manager.service || printf 'Restore GUI manually or reboot.\n' >&2; fi
}
trap cleanup EXIT
phase toolchain
install -d -m755 "$store" /etc/modprobe.d /usr/local/bin
if [[ $rust == missing ]]; then
    ((!offline)) || fatal 'offline: missing Rust'
    export RUSTUP_HOME=$tc/rustup CARGO_HOME=$tc/cargo
    phase rustup-bootstrap
    curl -q --proto '=https' --proto-redir '=https' --retry 3 -fsSL https://sh.rustup.rs -o "$work/rustup.sh"
    phase rust-toolchain
    sh "$work/rustup.sh" --default-toolchain 1.100.0 --profile minimal -y --no-modify-path
    phase rust-target
    "$CARGO_HOME/bin/rustup" target add x86_64-unknown-none --toolchain 1.100.0
    rust=$RUSTUP_HOME/toolchains/1.100.0-x86_64-unknown-linux-gnu/bin
fi
export PATH=$rust:$PATH RUSTC=$rust/rustc CARGO=$rust/cargo
[[ -x $rust/rustc && -x $rust/cargo ]] || fatal 'Rust installation failed'
libdir=$(rustc --target "$target" --print target-libdir)
compgen -G "$libdir/libcore-*.rlib" >/dev/null || fatal 'missing Rust target'
rustc --version
phase NVIDIA-download
if ((fetch)); then
    ((!offline)) || fatal 'offline: missing .run'
    install -d -m755 "$cache"
    curl -q --proto '=https' --proto-redir '=https' -fL --retry 3 -o "$work/download" "$url"
    phase NVIDIA-received
    run=$work/download
fi
phase kernel-object
extract=(python3 -IB tools/extract_gv100_firmware.py --family gv100)
if [[ -n $run ]]; then
    cp -- "$run" "$work/$file"
    run=$work/$file
    RUN_FILE=$run sh tools/fetch_580_kernel_object.sh "$work"
    obj=$work/nv-kernel.o_binary
    if ((fetch)); then install -m600 "$run" "$cache/$file"; fi
fi
phase firmware
if [[ -n $pack ]]; then
    "${extract[@]}" --verify-pack "$pack"
    if [[ $pack != "$fw" ]]; then cp "$pack" "$work/gv100.fw"; fi
else
    [[ -n $obj ]] || fatal 'missing NVIDIA object'
    "${extract[@]}" --rm-object "$obj" --out "$work/gv100.fw" --manifest "$work/manifest.json"
    "${extract[@]}" --verify-pack "$work/gv100.fw"
fi
rebuild() {
    if has update-initramfs; then update-initramfs -u -k "$k"
    elif has dracut; then dracut -f --kver "$k"
    elif has mkinitcpio; then mkinitcpio -P
    else fatal 'rebuild initramfs manually'; fi
}
if ((!offline)); then
    display_state
    if ((gui && (conflict || nouveau || vendor) && !risk)); then fatal 'GUI became active; review a new plan'; fi
    if ((block)); then
        printf '%s\n' 'blacklist nouveau' 'options nouveau modeset=0' >"$work/blacklist"
        if [[ -e $black ]]; then cmp -s "$work/blacklist" "$black" || fatal "refusing to overwrite $black"
        else
            install -m644 "$work/blacklist" "$black"
            sha256sum "$black" >"$store/blacklist.sha256"
        fi
        rebuild
    fi
    if ((dm && risk)); then systemctl stop display-manager.service; stopped=1; fi
    if ((nouveau)) && ! modprobe -r nouveau; then fatal 'nouveau busy; initramfs rebuilt. Reboot and rerun setup.'; fi
    if ((conflict)); then
        for m in nvidia_drm nvidia_uvm nvidia_peermem nvidia_modeset nvidia; do
            if [[ -d /sys/module/$m ]]; then modprobe -r "$m" || fatal "busy $m; stop GPU clients first"; fi
        done
        if ((${#remove[@]})); then
            printf 'Removing %s\n' "${remove[*]}"
            case $pm in
                apt-get) DEBIAN_FRONTEND=noninteractive apt-get remove -y "${remove[@]}";;
                dnf) dnf remove -y --noautoremove "${remove[@]}";;
                pacman) pacman -R --noconfirm "${remove[@]}";;
            esac
        else nvidia-uninstall -s; fi
    fi
    if ((vendor)); then
        sh "$run" "${flags[@]}"
        has nvidia-smi && [[ -n $(first /usr/{lib,lib64,lib/*,local/lib}/libcuda.so."$release") ]] || fatal 'NVIDIA userspace incomplete'
        if [[ $mode == hybrid ]]; then [[ $(modinfo -F version nvidia) == "$release" ]] || fatal 'stock driver mismatch'; fi
    fi
fi
printf '%s\n' "$k" >"$store/installing"
# Block modalias autoload before depmod. Explicit service load supplies PCI BDFs.
phase staging
printf '%s\n' 'blacklist nvidia_rs' >/etc/modprobe.d/zebra-v100.conf
# DKMS hooks can rebuild the initramfs, so install both policies first.
install -D -m644 "packaging/${rule##*/}" "$rule"
sha256sum "$rule" >"$store/headless.sha256"
udevadm control --reload-rules
if [[ -f $work/gv100.fw ]]; then
    install -D -m644 "$work/gv100.fw" "$fw"
    sha256sum "$fw" >"$store/firmware.sha256"
fi
if [[ ! -f $prebuilt ]]; then
    stage_source
fi
if [[ ! -f $prebuilt ]] && command -v dkms >/dev/null; then
    dkms add -m "$name" -v "$ver"
    touch "$store/dkms"
    phase dkms-build
    dkms build -m "$name" -v "$ver" -k "$k"
    phase dkms-install
    dkms install -m "$name" -v "$ver" -k "$k"
else
    printf 'Warning: direct install for %s only; install DKMS for future kernels.\n' "$k" >&2
    if [[ -f $prebuilt ]]; then
        ko=$prebuilt
    else
        make -C "$source_dir" -j"$(nproc)" modules_install INSTALL_MOD_PATH="$work/modules"
        shopt -s globstar nullglob
        built=("$work/modules"/**/nvidia_rs.ko{,.xz,.gz,.zst})
        ((${#built[@]}==1)) || fatal 'missing or ambiguous staged module'
        ko=${built[0]}
    fi
    [[ $(modinfo -F vermagic "$ko") == "$k "* && $(modinfo -F name "$ko") == nvidia_rs ]] || fatal 'wrong prebuilt module/kernel'
    dst=/lib/modules/$k/updates/zebra-v100/${ko##*/}
    [[ ! -e $dst && ! -L $dst ]] || fatal "will not replace $dst"
    install -D -m644 "$ko" "$dst"
    sha256sum "$dst" >"$store/direct.sha256"
fi
depmod -a "$k"
modinfo -p nvidia_rs | python3 -c 'import sys; params=sys.stdin.read(); sys.exit(not all(k+":" in params for k in "v100_zebra_auto_fastcheck v100_no_pmgr_sn v100_zebra_fabric_sn v100_zebra_fabric_ndiv v100_zebra_fabric_mask".split()))' || fatal 'another module shadows Zebra'
install_tools
systemctl enable zebra-v100.service
mv "$store/installing" "$store/installed"
phase cold-start
if ((dm)) && python3 -IB - <<'PY'
import runpy, subprocess
z=runpy.run_path('packaging/bin/zebra-v100')
try:
    with z['pause_pollers']():
        cards=z['discover']()[0]
        # Refresh only compute endpoints already enumerated at installation.
        targets=[str(p.resolve()) for d in cards if z['device_id'](d)!='1dba'
                 for p in (d,*d.glob('drm/*')) if (p/'uevent').is_file()]
        if targets:
            subprocess.run(['udevadm','trigger','--action=change','--settle',*targets],check=True)
        for card in cards:
            z['preflight'](card)
except ValueError as exc:
    if 'busy or inaccessible GPU' in str(exc):
        print(exc)
        raise SystemExit(0)
    raise
raise SystemExit(1)
PY
then
    printf 'Installed and enabled, NOT active: display or clients hold GV100. Reboot for first calibration before login. No GPU forcibly detached.\n' >&2
    exit 0
fi
systemctl start zebra-v100.service || fatal 'start failed: journalctl -u zebra-v100 -b; check Secure Boot and idle GPUs'
phase ready
"$bin" status
