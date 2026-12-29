#!/usr/bin/env bash
set -euo pipefail
src=$(cd "$(dirname "$0")" && pwd -P)
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
cc=${CC:-cc}
args=(-std=gnu2x -Wall -Wextra -Werror -O2 -fsanitize=address,undefined)
"$cc" "${args[@]}" "$src/zebra_model.c" -lz -o "$tmp/check"
"$tmp/check" "$@"
mkdir -p "$tmp/linux/sched"
for f in bitmap vmalloc sched/signal crc32 firmware sysfs ktime; do touch "$tmp/linux/$f.h"; done
"$cc" "${args[@]}" -Wno-unused-parameter -Wno-sign-compare -I"$tmp" "$src/probe_model.c" -lz -o "$tmp/probe"
"$tmp/probe"
