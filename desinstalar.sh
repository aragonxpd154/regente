#!/bin/sh
# Remove o Regente. Os seus dados (equipamentos, eventos, MIB importada) ficam em
# ~/.config/regente e ~/.local/share/regente; use --tudo para apagá-los também.
set -e
sudo apt-get remove -y regente || true
[ -f /etc/sysctl.d/60-regente-traps.conf ] && sudo rm -f /etc/sysctl.d/60-regente-traps.conf
if [ "${1:-}" = "--tudo" ]; then
  rm -rf "$HOME/.config/regente" "$HOME/.local/share/regente"
  echo "Regente e dados removidos."
else
  echo "Regente removido. Dados mantidos em ~/.config/regente e ~/.local/share/regente (apague com --tudo)."
fi
