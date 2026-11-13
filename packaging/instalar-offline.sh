#!/bin/sh
# Roda de dentro do instalador .run (não chame direto).
set -e
AQUI="$(cd "$(dirname "$0")" && pwd)"
P162=""
for a in "$@"; do [ "$a" = "--porta-162" ] && P162=1; done
verde() { printf '\033[1;32m%s\033[0m\n' "$*"; }
info() { printf '\033[1;36m==>\033[0m %s\n' "$*"; }

if [ "$(id -u)" = 0 ]; then
  echo "Rode como usuário normal (sem sudo): o instalador pede a senha só quando precisa." >&2
  exit 1
fi
info "Instalando o Regente e as dependências (pede a senha do sudo)"
# instala só as dependências que ainda não existem (nunca rebaixa versão de nada)
FALTAM=""
for d in "$AQUI"/deps/*.deb; do
  [ -e "$d" ] || continue
  P="$(dpkg-deb -f "$d" Package)"
  dpkg-query -W -f='${Status}' "$P" 2>/dev/null | grep -q "ok installed" || FALTAM="$FALTAM $d"
done
# shellcheck disable=SC2086
if ! sudo dpkg -i $FALTAM "$AQUI"/regente_*_all.deb; then
  info "Faltou alguma dependência fora do pacote; completando pelo apt (precisa de internet)"
  sudo apt-get install -f -y
fi

if ls "$AQUI"/referencias/*.mib >/dev/null 2>&1; then
  info "Importando a MIB do NetVX"
  regente importar-mib "$AQUI/referencias" || true
fi
for f in "$AQUI"/referencias/*; do
  [ -e "$f" ] || continue
  case "$f" in
    *.zip)
      info "Importando a MIB do NetVX: $(basename "$f")"
      regente importar-mib "$f" || true ;;
    *.tar.gz|*.tgz)
      info "Importando o catálogo de traps: $(basename "$f")"
      regente importar-catalogo "$f" || true ;;
  esac
done
if [ ! -f "$HOME/.local/share/regente/mibs/vr.mib" ]; then
  Z="$(/usr/bin/python3 -c 'import sys; sys.path.insert(0,"/usr/lib/regente"); from regente.importar import procurar_firmware as p; print(p() or "")')"
  if [ -n "$Z" ]; then info "Firmware do NetVX encontrado: $Z"; regente importar-mib "$Z" || true; fi
fi
[ -d "$HOME/.local/share/vidiem-em/prefix" ] && [ ! -f "$HOME/.local/share/regente/catalogo/Trap.ini" ] && \
  regente importar-catalogo >/dev/null 2>&1 && info "Catálogo de traps importado do Vidiem EM (Wine)" || true
if [ -n "$P162" ]; then sudo /usr/lib/regente/porta-162.sh; fi

verde "Regente instalado. Ele está no menu de aplicativos com o ícone."
[ -f "$HOME/.local/share/regente/mibs/vr.mib" ] || \
  echo "Na primeira vez que abrir, ele pede o zip do firmware do NetVX (de onde tira a MIB)."
