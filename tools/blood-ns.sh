#!/bin/sh
# Run a Blood command inside a private mount namespace that exposes the
# project-local Fedora dev headers and wgpu-native as system paths.
set -eu
ROOT="$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)"
P="$ROOT/.native"
export BLOOD_CC="$ROOT/tools/wgpu-cc"
exec unshare -rm sh -c '
  P="$1"; shift
  mount -t overlay overlay -o "lowerdir=/usr/include,upperdir=$P/inc-ovl/upper,workdir=$P/inc-ovl/work" "$P/inc-ovl/merged" || exit 90
  mount --bind "$P/inc-ovl/merged" /usr/include || exit 91
  mount --bind "$P/wgpu/include" /usr/local/include || exit 92
  mount --bind "$P/wgpu-lib-mount" /usr/local/lib || exit 93
  cd "$P/.."
  exec "$@"
' sh "$P" "$@"
