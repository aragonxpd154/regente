#!/usr/bin/env bash
# Gera um instalador único (.run) com o .deb do Regente e as dependências dentro,
# para instalar no Zorin OS / Ubuntu 24.04 sem depender de internet.
#
#   packaging/pacote-offline.sh
#   packaging/pacote-offline.sh --mib NetVx_Firmware_V8_4_7.zip --catalogo 5.6.0.tar.gz
#
# --mib e --catalogo embutem a MIB do NetVX e o catálogo de traps do Vidiem EM.
# Esses arquivos são da Harris/Imagine: o instalador gerado com eles é para uso
# interno da sua equipe e NÃO pode ser publicado (nem anexado a uma Release).
set -euo pipefail
RAIZ="$(cd "$(dirname "$0")/.." && pwd)"
MIB="" CAT=""
while [ $# -gt 0 ]; do
  case "$1" in
    --mib) MIB="$2"; shift ;;
    --catalogo) CAT="$2"; shift ;;
    *) echo "opção desconhecida: $1" >&2; exit 2 ;;
  esac
  shift
done
DEB="$("$RAIZ/packaging/build-deb.sh")"
VERSAO="$(basename "$DEB" | sed 's/regente_\(.*\)_all.deb/\1/')"
TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
mkdir -p "$TMP/regente/deps" "$TMP/regente/referencias"
cp "$DEB" "$TMP/regente/"
# dependências diretas (as que podem faltar num Zorin sem GNOME completo)
( cd "$TMP/regente/deps" && apt-get download python3-gi gir1.2-gtk-4.0 gir1.2-adw-1 \
    libadwaita-1-0 gir1.2-graphene-1.0 libgtk-4-1 libgtk-4-common librsvg2-common 2>&1 | grep -v '^Get:' || true )
INTERNO=""
# só o que interessa: vr.mib + aastra.mib e Trap.ini + páginas de ajuda (não o firmware/EM inteiros)
EXTR="$TMP/extrair"; mkdir -p "$EXTR"
if [ -n "$MIB" ]; then
  PYTHONPATH="$RAIZ" python3 -c "import sys; from regente.importar import importar_mib; importar_mib(sys.argv[1], sys.argv[2])" \
    "$MIB" "$EXTR/mibs"
  cp "$EXTR"/mibs/*.mib "$TMP/regente/referencias/"; INTERNO=1
fi
if [ -n "$CAT" ]; then
  PYTHONPATH="$RAIZ" python3 -c "import sys; from regente.importar import importar_catalogo; importar_catalogo(sys.argv[1], sys.argv[2])" \
    "$CAT" "$EXTR/cat"
  mkdir -p "$EXTR/em/Config" "$EXTR/em/Docs"
  cp "$EXTR/cat/Trap.ini" "$EXTR/em/Config/"
  [ -d "$EXTR/cat/Traps" ] && cp -r "$EXTR/cat/Traps" "$EXTR/em/Docs/"
  tar -czf "$TMP/regente/referencias/catalogo-traps.tar.gz" -C "$EXTR/em" Config Docs; INTERNO=1
fi
rm -rf "$EXTR"
cp "$RAIZ/packaging/instalar-offline.sh" "$TMP/regente/instalar.sh"
chmod +x "$TMP/regente/instalar.sh"
SUF="${INTERNO:+-interno}"
SAIDA="$RAIZ/dist/regente-${VERSAO}${SUF}-instalador.run"
{
  cat <<'CAB'
#!/bin/sh
# Instalador do Regente. Uso: sh regente-<versão>-instalador.run [--porta-162]
set -e
DIR="$(mktemp -d)"
trap 'rm -rf "$DIR"' EXIT
LINHA=$(awk '/^__ARQUIVO__$/ {print NR + 1; exit 0}' "$0")
tail -n +"$LINHA" "$0" | tar -xz -C "$DIR"
chmod -R a+rX "$DIR"   # o apt lê os .deb com o usuário _apt
sh "$DIR/regente/instalar.sh" "$@"
exit $?
__ARQUIVO__
CAB
  tar -czf - -C "$TMP" regente
} > "$SAIDA"
chmod +x "$SAIDA"
( cd "$RAIZ/dist" && sha256sum "$(basename "$SAIDA")" > "$(basename "$SAIDA").sha256" )
echo "$SAIDA"
[ -n "$INTERNO" ] && echo "ATENÇÃO: contém arquivos da Harris/Imagine. Uso interno; não publique." >&2 || true
