#!/bin/sh
# Deixa o Regente receber traps SNMP na porta padrão 162 sem rodar como root.
#   sudo /usr/lib/regente/porta-162.sh          liga
#   sudo /usr/lib/regente/porta-162.sh desligar volta ao padrão do sistema
# Sem isso o Regente escuta na 10162 e você aponta o Trap Destination do NetVX para ela.
set -e
ARQ=/etc/sysctl.d/60-regente-traps.conf
if [ "$(id -u)" != 0 ]; then echo "Rode com sudo." >&2; exit 1; fi
if [ "${1:-}" = desligar ]; then
  rm -f "$ARQ"
  sysctl -q -w net.ipv4.ip_unprivileged_port_start=1024
  echo "Porta 162 devolvida ao sistema. O Regente volta a usar a 10162."
else
  echo "net.ipv4.ip_unprivileged_port_start=162" > "$ARQ"
  sysctl -q -p "$ARQ"
  echo "Pronto: o Regente pode escutar traps na porta 162 (reabra o programa)."
fi
