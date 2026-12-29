#!/usr/bin/env bash
set -euo pipefail
umask 077
purge=0 toolchain=0 dry=0
for arg in "$@"; do
    case $arg in
        --purge-maps) purge=1;; --purge-toolchain) toolchain=1;; --dry-run) dry=1;;
        *) printf 'usage: sudo ./uninstall.sh [--purge-maps] [--purge-toolchain] [--dry-run]\n' >&2; exit 2;;
    esac
done
if ((dry)); then printf 'DRY RUN: stop Zebra; remove DKMS and owned blacklist; purge maps=%s toolchain=%s\n' "$purge" "$toolchain"; exit 0; fi
[[ $(uname -s) == Linux && $EUID == 0 ]] || { printf 'run sudo ./uninstall.sh on Linux\n' >&2; exit 1; }
export PATH=/usr/sbin:/usr/bin:/sbin:/bin:/usr/local/bin:/root/.cargo/bin
store=/var/lib/zebra-v100
maps=/lib/firmware/nvidia-rs/zebra
unit=/etc/systemd/system/zebra-v100.service
bin=/usr/local/bin/zebra-v100
cleanup_extras() {
    local black=/etc/modprobe.d/zebra-v100-blacklist-nouveau.conf
    if [[ -f $store/blacklist.sha256 && ! -L $black ]] && sha256sum --status -c "$store/blacklist.sha256"; then
        rm -f -- "$black" "$store/blacklist.sha256"
        if command -v update-initramfs >/dev/null; then update-initramfs -u
        elif command -v dracut >/dev/null; then dracut -f
        elif command -v mkinitcpio >/dev/null; then mkinitcpio -P
        else printf 'Rebuild initramfs manually.\n'; fi
    fi
    if ((toolchain)); then rm -rf -- "$store/toolchain"; fi
}
[[ -f $store/installed || -f $store/installing ]] || { cleanup_extras; exit 0; }
if [[ -e $unit ]]; then
    systemctl stop zebra-v100.service
    systemctl disable zebra-v100.service
fi
if [[ -e /run/zebra-v100.json || -e /run/zebra-v100-parked.json ]]; then "$bin" down; fi
[[ ! -e /sys/module/nvidia_rs ]] || { printf 'nvidia_rs still loaded; refusing removal.\n' >&2; exit 1; }
[[ ! -L $maps ]] || exit 1
shopt -s nullglob
files=("$maps"/zebra-*.zmap)
if [[ -f $store/installed ]] && ((${#files[@]})); then
    if ((!purge)); then
        install -d -m700 /var/backups/zebra-v100
        backup=$(mktemp -d /var/backups/zebra-v100/maps.XXXXXXXX)
        for f in "${files[@]}"; do
            [[ -f $f && ! -L $f ]] || exit 1
            cp -p -- "$f" "$backup/"
            cmp -s -- "$f" "$backup/${f##*/}"
        done
        printf 'Passport backup: %s\n' "$backup"
    fi
    rm -f -- "${files[@]}"
fi
rmdir "$maps" 2>/dev/null || true
for kind in firmware direct headless; do
    receipt=$store/$kind.sha256
    [[ -e $receipt ]] || continue
    if sha256sum --status -c "$receipt"; then
        read -r sum path <"$receipt"
        rm -f -- "$path"
        if [[ $kind == headless ]]; then
            udevadm control --reload-rules
            # Include inherited child tags (e.g. NVIDIA I2C adapters).
            udevadm trigger --action=change --settle --property-match=ID_SEAT=seat-zebra
        else
            rmdir "${path%/*}" 2>/dev/null || true
        fi
    else
        printf 'Leaving modified %s file.\n' "$kind" >&2
    fi
    rm -f "$receipt"
done
rm -f -- /etc/modprobe.d/zebra-v100.conf
if [[ -f $store/dkms ]]; then
    (umask 022; dkms remove -m zebra-v100 -v 1.1.0 --all)
    rm "$store/dkms"
fi
if [[ -f $store/installed ]]; then read -r k <"$store/installed"; else read -r k <"$store/installing"; fi
if [[ -d /lib/modules/$k ]]; then (umask 022; depmod -a "$k"); fi
rm -rf -- /usr/src/zebra-v100-1.1.0
if ((purge)); then rm -f -- "$store/qualified.json"; fi
rmdir /lib/firmware/nvidia-rs 2>/dev/null || true
rm -f -- "$bin" "$unit" /usr/local/lib/zebra-v100/rmapi_namespace_launcher.py /etc/modprobe.d/zebra-v100.conf /run/zebra-v100.lock
rm -f -- /usr/local/lib/zebra-v100/qualify.py
rm -f -- /usr/local/lib/zebra-v100/zebra_inspector.py
if [[ -L $bin-inspector && $(readlink "$bin-inspector") == zebra-v100 ]]; then rm -f -- "$bin-inspector"; fi
if [[ -f $store/desktop.sha256 ]]; then
    if sha256sum --status -c "$store/desktop.sha256"; then
        rm -f -- /usr/share/applications/zebra-v100-inspector.desktop
    fi
    rm -f -- "$store/desktop.sha256"
fi
rm -f -- /usr/local/lib/zebra-v100/zebra_doctor.py /usr/local/lib/zebra-v100/zmap_tools.py
rmdir /usr/local/lib/zebra-v100 2>/dev/null || true
rm -f -- "$store/installed" "$store/installing"
cleanup_extras
rmdir "$store" 2>/dev/null || true
systemctl daemon-reload
printf 'Zebra V100 removed.\n'
