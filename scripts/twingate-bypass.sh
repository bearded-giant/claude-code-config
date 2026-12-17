#!/usr/bin/env bash
# Keeps the devbox's own traffic off Twingate. Laptop ssh arrives through a Twingate connector inside stage and
# Twingate routes the stage ranges into its tunnel, so without this the replies leave by sdwan0 and ssh dies on
# `twingate start`. GitLab keeps its direct path so git never waits on Twingate resource auth.
#
# Usage (root):
#   twingate-bypass                           # apply the rules and the resolver drop-in (the boot unit runs this)
#   bash scripts/twingate-bypass.sh --install # copy to /usr/local/sbin, install and enable twingate-bypass.service

set -euo pipefail

TABLE=101
# shortcut: fixed list; add an entry when another Twingate resource covers something the box reaches natively
BYPASS_TO="10.101.0.0/16 136.70.120.54"
BYPASS_DOMAINS="~gitlab.rechargeapps.net ~gitlab.infra.rechargeapps.net"
DROPIN=/etc/systemd/resolved.conf.d/twingate-bypass.conf

if [ "${1:-}" = --install ]; then
  install -m 0755 "$0" /usr/local/sbin/twingate-bypass
  cat > /etc/systemd/system/twingate-bypass.service <<'UNIT'
[Unit]
Description=Keep the devbox's own traffic off Twingate
Wants=network-online.target
After=network-online.target systemd-resolved.service
Before=twingate.service

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/usr/local/sbin/twingate-bypass

[Install]
WantedBy=multi-user.target twingate.service
UNIT
  systemctl daemon-reload
  systemctl enable twingate-bypass >/dev/null 2>&1
  systemctl restart twingate-bypass
  exit 0
fi

read -r _ _ gw _ dev _ < <(ip -4 route show default)
src=$(ip -4 -o addr show dev "$dev" | awk '{sub(/\/.*/, "", $4); print $4; exit}')
[ -n "$gw" ] && [ -n "$src" ] || { echo "twingate-bypass: no default route or address on $dev" >&2; exit 1; }
ip route replace "$gw" dev "$dev" scope link table "$TABLE"
ip route replace default via "$gw" dev "$dev" table "$TABLE"
while ip rule del lookup "$TABLE" 2>/dev/null; do :; done
ip rule add from "$src" lookup "$TABLE" priority 100
for to in $BYPASS_TO; do ip rule add to "$to" lookup "$TABLE" priority 101; done

want=$(printf '[Resolve]\nDomains=%s' "$BYPASS_DOMAINS")
if [ "$(cat "$DROPIN" 2>/dev/null)" != "$want" ]; then
  mkdir -p "$(dirname "$DROPIN")"
  printf '%s\n' "$want" > "$DROPIN"
  systemctl reload systemd-resolved
fi
echo "twingate-bypass: from $src, to $BYPASS_TO via $gw dev $dev (table $TABLE); resolver $BYPASS_DOMAINS"
