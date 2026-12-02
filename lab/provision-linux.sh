#!/usr/bin/env bash
# Run explicitly as root on an isolated Linux lab host. No default accounts or paths.
set -euo pipefail
if [[ $# -ne 4 ]]; then
  echo 'usage: provision-linux.sh ACP_HOME GROUP USER_A USER_B' >&2
  exit 2
fi
ACP_LAB_HOME=$1
ACP_LAB_GROUP=$2
ACP_LAB_USER_A=$3
ACP_LAB_USER_B=$4
[[ $EUID -eq 0 ]] || { echo 'root required' >&2; exit 5; }
[[ $ACP_LAB_HOME = /* && $ACP_LAB_HOME != / ]] || { echo 'ACP_HOME must be absolute and non-root' >&2; exit 2; }
[[ $ACP_LAB_USER_A != "$ACP_LAB_USER_B" ]] || { echo 'distinct accounts required' >&2; exit 2; }
for name in "$ACP_LAB_GROUP" "$ACP_LAB_USER_A" "$ACP_LAB_USER_B"; do
  [[ $name =~ ^[a-z_][a-z0-9_-]*$ ]] || { echo "invalid account/group: $name" >&2; exit 2; }
done
if ! getent group "$ACP_LAB_GROUP" >/dev/null; then groupadd "$ACP_LAB_GROUP"; fi
for account in "$ACP_LAB_USER_A" "$ACP_LAB_USER_B"; do
  if ! id "$account" >/dev/null 2>&1; then useradd --create-home --shell /bin/bash "$account"; fi
  usermod -a -G "$ACP_LAB_GROUP" "$account"
done
install -d -m 2770 -g "$ACP_LAB_GROUP" "$ACP_LAB_HOME"
ACP_LAB_GID=$(getent group "$ACP_LAB_GROUP" | cut -d: -f3)
ACP_LAB_REPO=$(cd "$(dirname "$0")/.." && pwd)
ACP_HOME="$ACP_LAB_HOME" ACP_SHARED_GID="$ACP_LAB_GID" PYTHONPATH="$ACP_LAB_REPO" \
  python3 -c 'from acp.storage import Storage; Storage().init()'
echo "ACP_HOME=$ACP_LAB_HOME"
echo "ACP_SHARED_GID=$ACP_LAB_GID"
echo 'Provisioned accounts and initialized ACP_HOME. Run the probe under each account.'
