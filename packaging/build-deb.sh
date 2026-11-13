#!/usr/bin/env bash
# Gera o pacote .deb do Regente em dist/.   uso: packaging/build-deb.sh
set -euo pipefail
RAIZ="$(cd "$(dirname "$0")/.." && pwd)"
VERSAO="$(python3 -c "import sys; sys.path.insert(0, '$RAIZ'); import regente; print(regente.__version__)")"
ID=io.github.aragonxpd154.regente
PKG="$(mktemp -d)/regente_${VERSAO}_all"

install -d "$PKG/DEBIAN" "$PKG/usr/lib/regente/regente" "$PKG/usr/bin"
install -m 644 "$RAIZ"/regente/*.py "$RAIZ/regente/vr_templates.json" "$PKG/usr/lib/regente/regente/"
install -m 755 "$RAIZ/packaging/regente-wrapper.sh" "$PKG/usr/bin/regente"
install -m 755 "$RAIZ/packaging/porta-162.sh" "$PKG/usr/lib/regente/porta-162.sh"
install -Dm 644 "$RAIZ/assets/logo.svg" "$PKG/usr/share/icons/hicolor/scalable/apps/$ID.svg"
for d in "$RAIZ"/packaging/icones/*/; do
  install -Dm 644 "$d/$ID.png" "$PKG/usr/share/icons/hicolor/$(basename "$d")/apps/$ID.png"
done
install -Dm 644 "$RAIZ/packaging/$ID.desktop" "$PKG/usr/share/applications/$ID.desktop"
install -Dm 644 "$RAIZ/packaging/$ID.metainfo.xml" "$PKG/usr/share/metainfo/$ID.metainfo.xml"
install -Dm 644 "$RAIZ/packaging/$ID-vr.xml" "$PKG/usr/share/mime/packages/$ID-vr.xml"
install -Dm 644 "$RAIZ/README.md" "$PKG/usr/share/doc/regente/README.md"
install -Dm 644 "$RAIZ/CHANGELOG.md" "$PKG/usr/share/doc/regente/CHANGELOG.md"
install -Dm 644 "$RAIZ/LICENSE" "$PKG/usr/share/doc/regente/copyright"

TAM=$(du -sk "$PKG/usr" | cut -f1)
cat > "$PKG/DEBIAN/control" <<CTL
Package: regente
Version: $VERSAO
Section: net
Priority: optional
Architecture: all
Depends: python3 (>= 3.10), python3-gi, gir1.2-gtk-4.0, gir1.2-adw-1 (>= 1.5), libadwaita-1-0 (>= 1.5)
Recommends: librsvg2-common
Installed-Size: $TAM
Maintainer: Marcos Santos <https://github.com/aragonxpd154>
Homepage: https://github.com/aragonxpd154/regente
Description: gerência de NetVX e FlexiCoder para Linux (GTK4)
 O Regente fala SNMP com chassis NetVX e FlexiCoder e monta as telas a partir
 da MIB do NetVX importada pelo usuário: chassi com módulos e LEDs,
 cross-conexões por arrastar e soltar, receptor de traps com histórico e
 notificações, e backups .vr do Vidiem EM (abrir, comparar, restaurar e salvar).
 Não inclui arquivos dos fabricantes.
CTL
cat > "$PKG/DEBIAN/postinst" <<'POS'
#!/bin/sh
set -e
rm -rf /usr/lib/regente/regente/__pycache__
/usr/bin/python3 -m compileall -q /usr/lib/regente/regente >/dev/null 2>&1 || true
exit 0
POS
cat > "$PKG/DEBIAN/prerm" <<'POS'
#!/bin/sh
rm -rf /usr/lib/regente/regente/__pycache__
exit 0
POS
chmod 755 "$PKG/DEBIAN/postinst" "$PKG/DEBIAN/prerm"

mkdir -p "$RAIZ/dist"
dpkg-deb --root-owner-group --build "$PKG" "$RAIZ/dist/regente_${VERSAO}_all.deb" >/dev/null
( cd "$RAIZ/dist" && sha256sum "regente_${VERSAO}_all.deb" > "regente_${VERSAO}_all.deb.sha256" )
echo "$RAIZ/dist/regente_${VERSAO}_all.deb"
