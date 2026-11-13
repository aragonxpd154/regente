#!/bin/bash
# Instalador do Harris Vidiem EM para Linux (Zorin OS / Ubuntu) via Wine.
#
#   ./instalar.sh <pacote-do-vidiem>          (o .tar.gz ou a pasta 5.6.0)
#   ./instalar.sh --dependencias <pacote>     instala o Wine 32 bits antes (pede sudo)
#   ./instalar.sh --porta-162 <pacote>        libera a porta UDP/162 para usuario comum (pede sudo)
#
# Instala por usuario, sem mexer no sistema: tudo fica em ~/.local/share/vidiem-em
set -e

AQUI="$(cd "$(dirname "$0")" && pwd)"
BASE="${VIDIEM_HOME:-$HOME/.local/share/vidiem-em}"
DEPS=0; PORTA162=0; ORIGEM=""

for a in "$@"; do
    case "$a" in
        --dependencias) DEPS=1 ;;
        --porta-162) PORTA162=1 ;;
        -h|--help) sed -n 2,9p "$0"; exit 0 ;;
        *) ORIGEM="$a" ;;
    esac
done

msg()  { printf '\033[1;34m==>\033[0m %s\n' "$*"; }
aviso(){ printf '\033[1;33m[aviso]\033[0m %s\n' "$*"; }
erro() { printf '\033[1;31m[erro]\033[0m %s\n' "$*" >&2; exit 1; }

[ -n "$ORIGEM" ] || erro "informe o pacote do Vidiem: ./instalar.sh /caminho/62cc7b09-5.6.0.tar.gz"
[ -e "$ORIGEM" ] || erro "nao encontrei: $ORIGEM"

# ---------------------------------------------------------------- dependencias
if [ "$DEPS" = 1 ]; then
    msg "Instalando Wine 32 bits (sudo)..."
    sudo dpkg --add-architecture i386
    sudo apt-get update
    sudo apt-get install -y wine wine32:i386 python3
fi
command -v wine >/dev/null || erro "Wine nao instalado. Rode: ./instalar.sh --dependencias \"$ORIGEM\""
command -v python3 >/dev/null || erro "python3 nao encontrado (sudo apt install python3)"
if command -v dpkg >/dev/null && ! dpkg -l 'wine32*' 2>/dev/null | grep -q '^ii'; then
    aviso "pacote wine32 (32 bits) nao aparece instalado; se a criacao do prefixo falhar, rode com --dependencias"
fi
msg "Wine: $(wine --version 2>/dev/null)"

# ---------------------------------------------------------------- pacote
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
if [ -d "$ORIGEM" ]; then
    SRC="$(cd "$ORIGEM" && pwd)"
else
    msg "Extraindo $(basename "$ORIGEM")..."
    tar -xzf "$ORIGEM" -C "$TMP"
    SRC="$(dirname "$(find "$TMP" -path '*/Program/Em.exe' | head -1)")/.."
    SRC="$(cd "$SRC" && pwd)"
fi
[ -f "$SRC/Program/Em.exe" ] || erro "pacote invalido: nao achei Program/Em.exe"
VERSAO="$(basename "$SRC")"
[[ "$VERSAO" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || VERSAO="5.6.0"
msg "Vidiem versao $VERSAO"

DLL="$AQUI/wsnmp32/wsnmp32.dll"
if [ ! -f "$DLL" ]; then
    command -v i686-w64-mingw32-gcc >/dev/null || erro "wsnmp32.dll nao compilada e mingw ausente (sudo apt install gcc-mingw-w64-i686)"
    msg "Compilando wsnmp32.dll..."
    make -C "$AQUI/wsnmp32" wsnmp32.dll
fi

# ---------------------------------------------------------------- prefixo Wine
export WINEPREFIX="$BASE/prefix" WINEARCH=win32 WINEDEBUG=-all
export WINEDLLOVERRIDES="winemenubuilder.exe=d;mscoree=d;mshtml=d"
mkdir -p "$BASE"
if [ ! -f "$WINEPREFIX/system.reg" ]; then
    msg "Criando prefixo Wine 32 bits (pode levar 1 minuto)..."
    wineboot -i >/dev/null 2>&1 || erro "falha ao criar o prefixo Wine em $WINEPREFIX"
    wineserver -w
fi

APP="$WINEPREFIX/drive_c/Program Files/Harris/Vidiem/$VERSAO"
TRAPDIR="$WINEPREFIX/drive_c/Program Files/Harris/Vidiem/TrapService"
msg "Copiando o Vidiem para o prefixo..."
mkdir -p "$APP" "$TRAPDIR/Log"
if [ -d "$APP/Data" ]; then
    # preserva dispositivos/usuarios ja cadastrados numa reinstalacao
    cp -rn "$SRC/Data/." "$APP/Data/" 2>/dev/null || true
    rsync -a --exclude Data "$SRC/" "$APP/" 2>/dev/null || (cd "$SRC" && tar --exclude ./Data -cf - . | tar -xf - -C "$APP")
else
    cp -r "$SRC/." "$APP/"
fi
cp "$DLL" "$APP/Program/wsnmp32.dll"
mkdir -p "$APP/Data/Devices" "$APP/Data/Users" "$APP/Data/Descrambler"

msg "Gravando configuracao no registro do Wine..."
WIN_APP="C:\\Program Files\\Harris\\Vidiem\\$VERSAO"
WIN_TRAP="C:\\Program Files\\Harris\\Vidiem\\TrapService"
KEY="HKLM\\Software\\Harris\\Vidiem\\$VERSAO"
wine reg add "$KEY" /v Vendor /d "Harris" /f >/dev/null 2>&1
wine reg add "$KEY" /v InstallDir /d "$WIN_APP" /f >/dev/null 2>&1
wine reg add "$KEY" /v TrapServiceDir /d "$WIN_TRAP" /f >/dev/null 2>&1
wine reg add "HKCU\\Software\\Wine\\AppDefaults\\Em.exe\\DllOverrides" /v wsnmp32 /d native /f >/dev/null 2>&1
# Esconde a unidade Z: (raiz do Linux) dos dialogos de arquivo nao e necessario; mantemos.
wineserver -w

# ---------------------------------------------------------------- arquivos do lancador
msg "Instalando lancador e auxiliar de login..."
mkdir -p "$BASE/libexec" "$HOME/.local/bin" "$HOME/.local/share/applications" "$HOME/.local/share/icons/hicolor/32x32/apps"
install -m 755 "$AQUI/libexec/ntlm_auth" "$BASE/libexec/ntlm_auth"
install -m 755 "$AQUI/bin/vidiem-em" "$HOME/.local/bin/vidiem-em"
echo "VIDIEM_VERSAO=$VERSAO" > "$BASE/vidiem.conf"
python3 "$AQUI/libexec/ico2png.py" "$APP/Program/Em.ico" "$HOME/.local/share/icons/hicolor/32x32/apps/vidiem-em.png" 2>/dev/null || true
cp "$AQUI/desinstalar-em-wine.sh" "$BASE/desinstalar.sh"; chmod 755 "$BASE/desinstalar.sh"

cat > "$HOME/.local/share/applications/vidiem-em.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Vidiem EM (Windows/Wine)
GenericName=Gerencia NetVX / FlexiCoder
Comment=Harris Vidiem EM $VERSAO (Wine)
Exec=$HOME/.local/bin/vidiem-em
Icon=vidiem-em
Terminal=false
Categories=Network;Monitor;
StartupWMClass=em.exe
Actions=debug;pasta;

[Desktop Action debug]
Name=Abrir com logs de depuracao
Exec=$HOME/.local/bin/vidiem-em --debug

[Desktop Action pasta]
Name=Abrir pasta de instalacao
Exec=$HOME/.local/bin/vidiem-em --pasta
EOF
update-desktop-database "$HOME/.local/share/applications" >/dev/null 2>&1 || true
gtk-update-icon-cache -q "$HOME/.local/share/icons/hicolor" >/dev/null 2>&1 || true

# ---------------------------------------------------------------- porta 162
if [ "$PORTA162" = 1 ]; then
    msg "Liberando portas a partir de 162 para usuario comum (sudo)..."
    echo "net.ipv4.ip_unprivileged_port_start=162" | sudo tee /etc/sysctl.d/60-vidiem-snmptrap.conf >/dev/null
    sudo sysctl -q -p /etc/sysctl.d/60-vidiem-snmptrap.conf
fi

# ---------------------------------------------------------------- checagens
[ -x /usr/sbin/unix_chkpwd ] || [ -x /sbin/unix_chkpwd ] || aviso "unix_chkpwd nao encontrado: o login do Vidiem vai falhar. Use VIDIEM_LOGIN=livre vidiem"
case ":$PATH:" in *":$HOME/.local/bin:"*) ;; *) aviso "~/.local/bin nao esta no PATH; abra pelo menu ou rode $HOME/.local/bin/vidiem-em" ;; esac

echo
msg "Pronto! Abra \"Vidiem EM (Windows/Wine)\" no menu, ou rode: vidiem-em"
echo "    Login:   $(id -un)   (seu usuario do Linux)"
echo "    Senha:   a sua senha do Linux"
echo "    Dominio: qualquer valor"
echo "    Instalado em: $APP"
echo "    Desinstalar:  $BASE/desinstalar.sh"
