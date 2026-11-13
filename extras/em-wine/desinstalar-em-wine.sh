#!/bin/bash
# Remove o Vidiem para Linux deste usuario.
#   desinstalar.sh             remove tudo (pede confirmacao)
#   desinstalar.sh --manter-dados   salva Data/ (dispositivos e usuarios) em ~/vidiem-dados-<data>
BASE="${VIDIEM_HOME:-$HOME/.local/share/vidiem-em}"
read -r -p "Remover o Vidiem de $BASE? [s/N] " r
[ "$r" = s ] || [ "$r" = S ] || exit 0
if [ "$1" = "--manter-dados" ]; then
    D="$HOME/vidiem-dados-$(date +%Y%m%d)"
    for d in "$BASE"/prefix/drive_c/Program\ Files/Harris/Vidiem/*/Data; do
        [ -d "$d" ] && mkdir -p "$D" && cp -r "$d" "$D/" && echo "Dados salvos em $D"
    done
fi
WINEPREFIX="$BASE/prefix" wineserver -k 2>/dev/null
rm -rf "$BASE"
rm -f "$HOME/.local/bin/vidiem-em" "$HOME/.local/share/applications/vidiem-em.desktop" \
      "$HOME/.local/share/icons/hicolor/32x32/apps/vidiem-em.png"
[ -f /etc/sysctl.d/60-vidiem-snmptrap.conf ] && echo "Para desfazer a liberacao da porta 162: sudo rm /etc/sysctl.d/60-vidiem-snmptrap.conf"
echo "Vidiem removido."
