#!/usr/bin/env bash
# Build libotftrace.so (QNX 6.5 ARM, emulator only) and optionally push it to the running emulator guest.
# Usage: ./build.sh [--push]
set -euo pipefail
cd "$(dirname "$0")"
source ../vendor/nbte/c/qnx-build.sh
mkdir -p build
tmp="$(mktemp -d "${TMPDIR:-/tmp}/otftrace.XXXXXX")"
_qnx_compile "$tmp/otftrace.o" otftrace.c
_qnx_stub "$tmp/libc.so.3" libc.so.3 open write vsnprintf snprintf
"$QNX_LLD" -m armelf -shared -soname libotftrace.so --hash-style=sysv -z max-page-size=0x1000 \
    -o build/libotftrace.so "$tmp/otftrace.o" "$tmp/libc.so.3"
rm -rf "${tmp:?}"
echo "built build/libotftrace.so"
if [[ ${1:-} == --push ]]; then
    (cd .. && PYTHONPATH=vendor python3 -m nbte.emu.guest upload otftrace/build/libotftrace.so /dev/shmem/libotftrace.so)
    echo "next HMI restart (nbt_dev.py deploy/restart) preloads it; trace in /dev/shmem/otf.log"
fi
