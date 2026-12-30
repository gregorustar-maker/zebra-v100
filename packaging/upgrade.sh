#!/usr/bin/env bash
# Sourced by install.sh after consent and the exclusive installer lock.
# Never run first-install dependency, display, firmware or vendor-driver steps here.
cluster_state() {
    python3 -IB -c 'import runpy; print(runpy.run_path("packaging/bin/zebra-v100")["upgrade_state"]())'
}

check_module() {
    local params
    params=$(modinfo -p "$1") || return 1
    [[ $params == *'v100_zebra_auto_fastcheck:'* && $params == *'pci_target:'* ]]
}

# Only delete the new registration if we never reached the switch. In particular
# never remove a pre-existing build or try to "repair" an unrecognized module.
upgrade_exit() {
    local rc=$?
    trap - EXIT
    if [[ -n $scratch ]]; then rm -rf -- "$scratch"; fi
    if ((staged)); then
        if ((!added)) || dkms remove -m "$name" -v "$ver" --all; then
            rm -rf -- "$source_dir"
        fi
    fi
    if ((rc)) && [[ -n $backup ]]; then printf 'Upgrade stopped. Backup: %s\n' "$backup" >&2; fi
    exit "$rc"
}

upgrade_zebra() {
    local old_ver old_ko line status active file tool direct=0
    scratch='' backup='' staged=0 added=0
    trap upgrade_exit EXIT
    for tool in dkms modinfo depmod python3 systemctl; do has "$tool" || fatal "missing $tool"; done
    [[ $rust != missing ]] || fatal 'existing Rust toolchain + x86_64-unknown-none required; not modifying it'
    [[ -f $store/installed && -x $bin && ! -e $store/installing ]] || fatal 'no complete Zebra installation'
    for file in "$store" "$store/installed" "$store/dkms" "$store/desktop.sha256" "$bin" "$unit" "$desktop" /usr/local/lib/zebra-v100 "$source_dir"; do
        [[ ! -L $file ]] || fatal "unexpected symlink: $file"
    done
    if [[ -L $bin-inspector || -e $bin-inspector ]]; then
        [[ $(readlink "$bin-inspector") == zebra-v100 ]] || fatal 'foreign Inspector launcher'
    fi
    old_ko=$(modinfo -n nvidia_rs) || fatal 'cannot identify installed nvidia_rs'
    [[ -f $old_ko && ! -L $old_ko ]] && check_module "$old_ko" || fatal 'foreign nvidia_rs on disk'
    # installed records a kernel, not the package version. Trust DKMS for
    # the latter, even if an administrator has independently updated the CLI.
    old_ver=''
    if [[ -f $store/dkms ]]; then
        status=$(LC_ALL=C dkms status -m "$name" -k "$k")
        while IFS= read -r line; do
            line=${line%" (Original modules exist)"}
            if [[ $line =~ ^zebra-v100(/|,\ )([0-9]+\.[0-9]+\.[0-9]+),.*:\ installed$ ]]; then
                [[ -z $old_ver ]] || fatal 'ambiguous Zebra DKMS ownership'
                old_ver=${BASH_REMATCH[2]}
            fi
        done <<<"$status"
        [[ -n $old_ver && $old_ko =~ ^(/usr)?/lib/modules/[^/]+/(updates(/(dkms|zebra-v100))?|extra(/zebra-v100)?)/nvidia_rs\.ko(\.(xz|gz|zst))?$ ]] || fatal 'foreign or modified DKMS module'
    elif [[ -f $store/direct.sha256 ]] && sha256sum --status -c "$store/direct.sha256"; then
        read -r _ file <"$store/direct.sha256"
        [[ $file -ef $old_ko ]] || fatal 'foreign module shadows Zebra'
        old_ver=$("$bin" --version)
        [[ $old_ver =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || fatal 'unknown installed version'
        direct=1
    else
        fatal 'missing Zebra module receipt'
    fi
    cluster_state >/dev/null || fatal 'refusing unmanaged nvidia_rs'
    export PATH=$rust:$PATH RUSTC=$rust/rustc CARGO=$rust/cargo
    scratch=$(mktemp -d "$store/.rollback.XXXXXXXX")
    chmod 700 "$scratch"
    for file in "$bin" "$bin-inspector" "$unit" "$desktop" "$old_ko"; do
        if [[ -e $file || -L $file ]]; then cp -a -- "$file" "$scratch/"; fi
    done
    # The helper directory has the same basename as the CLI. Keep them separate.
    mkdir "$scratch/lib"
    if [[ -d /usr/local/lib/zebra-v100 ]]; then cp -a -- /usr/local/lib/zebra-v100 "$scratch/lib/"; fi
    # A subsequent normal up may refresh a passport or add a qualified profile.
    # Keep the pre-switch bytes too, without touching the live cache or toolchain.
    if [[ -d /lib/firmware/nvidia-rs/zebra ]]; then cp -a -- /lib/firmware/nvidia-rs/zebra "$scratch/passports"; fi
    if [[ -d /etc/zebra-v100 ]]; then cp -a -- /etc/zebra-v100 "$scratch/config"; fi
    printf '%s\n' "$old_ko" >"$scratch/module.path"
    backup=$store/rollback-$old_ver-$(date -u +%Y%m%dT%H%M%SZ)-$$
    mv -T -- "$scratch" "$backup"
    scratch=''
    phase "rollback: $backup"
    if [[ $old_ver != "$ver" || $direct == 1 ]]; then
        [[ ! -e $source_dir && ! -e /var/lib/dkms/$name/$ver ]] || fatal 'target version already staged; inspect DKMS'
        staged=1
        stage_source
        dkms add -m "$name" -v "$ver"
        added=1
        phase dkms-build
        dkms build -m "$name" -v "$ver" -k "$k"
    else
        phase 'same version: reuse installed DKMS build'
    fi
    # Recheck after the potentially long build. down performs its own locked
    # fuser check immediately before detach. Never stop a busy systemd unit.
    active=$(cluster_state)
    if [[ $active == idle && $count -gt 0 ]]; then
        "$bin" down
    elif [[ $active != stopped ]]; then
        active=defer
    fi
    staged=0
    phase dkms-install
    if ((direct)); then rm -- "$old_ko"; fi
    # DKMS replaces the selected version on disk, without rmmod. The NVIDIA
    # ABI version may be unchanged between different Zebra package versions.
    if ! dkms install -m "$name" -v "$ver" -k "$k" --force; then
        if ((direct)); then cp -a -- "$backup/${old_ko##*/}" "$old_ko"
        else dkms install -m "$name" -v "$old_ver" -k "$k" --force; fi
        depmod -a "$k"
        if [[ $active == idle ]]; then "$bin" up; fi
        fatal 'DKMS installation failed; restored previous module'
    fi
    touch "$store/dkms"
    if ((direct)); then rm -- "$store/direct.sha256"; fi
    depmod -a "$k"
    check_module nvidia_rs || fatal 'another module shadows Zebra'
    install_tools
    if ((!direct)) && [[ $old_ver != "$ver" ]]; then
        dkms remove -m "$name" -v "$old_ver" --all
        depmod -a "$k"
        check_module nvidia_rs || fatal 'missing Zebra module after DKMS cleanup'
    fi
    printf '%s\n' "$k" >"$store/installed.new"
    mv -f -- "$store/installed.new" "$store/installed"
    case $active in
        idle) "$bin" up; phase "Zebra $ver active";;
        defer) printf 'Zebra V100 %s installed on disk. GPUs busy or idle state uncertain; no clients stopped. When idle: sudo zebra-v100 down && sudo zebra-v100 up (or reboot).\n' "$ver";;
        stopped) printf 'Zebra V100 %s installed on disk. Start with sudo zebra-v100 up when cards are present.\n' "$ver";;
    esac
}
