#!/bin/sh
# Roda o Regente direto do código, sem instalar.   ./regente.sh [arquivo.vr]
RAIZ="$(cd "$(dirname "$0")" && pwd)"
export PYTHONPATH="$RAIZ${PYTHONPATH:+:$PYTHONPATH}"
# usa o Python do sistema que tem o PyGObject (pyenv/conda/alternatives podem apontar para outro)
for PY in /usr/bin/python3 /usr/bin/python3.12 /usr/bin/python3.13 /usr/bin/python3.11 /usr/bin/python3.10; do
  [ -x "$PY" ] && "$PY" -c "import gi" 2>/dev/null && exec "$PY" -m regente "$@"
done
echo "regente: falta o PyGObject. Instale com: sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-adw-1" >&2
exit 1
