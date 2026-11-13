#!/usr/bin/env bash
# Instala o Regente a partir do código (gera o .deb e instala com o apt).
#   ./instalar.sh [--mib NetVx_Firmware.zip] [--catalogo pacote-do-EM.tar.gz] [--porta-162]
set -euo pipefail
RAIZ="$(cd "$(dirname "$0")" && pwd)"
MIB="" CAT="" P162=""
while [ $# -gt 0 ]; do
  case "$1" in
    --mib) MIB="$2"; shift ;;
    --catalogo) CAT="$2"; shift ;;
    --porta-162) P162=1 ;;
    -h|--help) sed -n '2,3p' "$0"; exit 0 ;;
    *) echo "opção desconhecida: $1" >&2; exit 2 ;;
  esac
  shift
done
if [ "$(id -u)" = 0 ]; then echo "Rode sem sudo; a senha é pedida só para o apt." >&2; exit 1; fi
command -v dpkg-deb >/dev/null || { echo "Precisa do dpkg-deb (Debian/Ubuntu/Zorin)." >&2; exit 1; }
DEB="$("$RAIZ/packaging/build-deb.sh")"
sudo apt-get install -y "$DEB"
[ -n "$MIB" ] && regente importar-mib "$MIB"
[ -n "$CAT" ] && regente importar-catalogo "$CAT"
[ -n "$P162" ] && sudo /usr/lib/regente/porta-162.sh
echo "Regente instalado. Abra pelo menu de aplicativos ou com: regente"
