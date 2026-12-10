#!/usr/bin/env bash
# Build hmictl (QNX 6.5 ARM, emulator dev tool): the sdk/native/hudsend sender retargeted from MOST HUDTerminal (0x82)
# to the head unit's own MOST HMIControl FBlock (0xCF, instance 1), which HmiMain3D serves itself.
#
#   hmictl [-v] [-t SECONDS] 1:FKT:HEX...      e.g. PluginUnload 0xC33 / PluginLoad 0xC32 (see nbt_dev.py --hot)
#
# No source copy: HudSend's sources are copied into build/ and only the FBlock constant is changed there.
# Usage: ./build.sh [--push]     --push uploads it to /dev/shmem/hmictl in the running emulator guest.
set -euo pipefail
cd "$(dirname "$0")"
source ../vendor/nbte/c/qnx-build.sh
mkdir -p build/src
cp ../vendor/hudsend/src/*.c ../vendor/hudsend/src/*.h build/src/
sed -i.orig 's/^#define HS_HUD_TERMINAL  0x82$/#define HS_HUD_TERMINAL  0xCF/' build/src/hudsend.h
grep -q '^#define HS_HUD_TERMINAL  0xCF$' build/src/hudsend.h || { echo "hmictl: FBlock constant not found in hudsend.h" >&2; exit 1; }
# libsys_dsi_servicebroker calls socket() without listing libsocket: the process has to load it.
QNX_LINK_SOCKET=1 qnx_exe build/hmictl build/src/hudsend.c build/src/main.c
if [[ ${1:-} == --push ]]; then
    (cd .. && PYTHONPATH=vendor python3 -m nbte.emu.guest upload hmictl/build/hmictl /dev/shmem/hmictl)
fi
