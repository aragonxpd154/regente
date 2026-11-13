# -*- coding: utf-8 -*-
"""Importa os arquivos de referencia que nao podem ir junto com o Regente.

A MIB do NetVX (vr.mib + aastra.mib) vem no zip de firmware da Harris/Imagine;
o catalogo de traps (Trap.ini + paginas de ajuda) vem no pacote do Vidiem EM.
Os dois sao de quem tem o equipamento, entao o Regente so os copia para
~/.local/share/regente na primeira vez.
"""
import os
import shutil
import tarfile
import tempfile
import zipfile

from .dados import DATA_DIR

MIB_DIR = os.path.join(DATA_DIR, "mibs")
CAT_DIR = os.path.join(DATA_DIR, "catalogo")
MIBS = ("vr.mib", "aastra.mib")
EM_WINE = os.path.expanduser("~/.local/share/vidiem-em/prefix/drive_c/Program Files/Harris/Vidiem")


class ErroImportacao(Exception):
    pass


def _copiar_mibs_de_pasta(pasta, destino):
    achados = {}
    for raiz, _dirs, arqs in os.walk(pasta):
        for a in arqs:
            if a.lower() in MIBS and a.lower() not in achados:
                achados[a.lower()] = os.path.join(raiz, a)
    return achados


def importar_mib(origem, destino=MIB_DIR):
    """origem: zip do firmware, pasta ou arquivo .mib. Devolve os nomes copiados."""
    origem = os.path.expanduser(origem)
    if not os.path.exists(origem):
        raise ErroImportacao(f"{origem} não existe")
    os.makedirs(destino, exist_ok=True)
    copiados = []
    if os.path.isdir(origem):
        for nome, cam in _copiar_mibs_de_pasta(origem, destino).items():
            shutil.copy(cam, os.path.join(destino, nome))
            copiados.append(nome)
    elif zipfile.is_zipfile(origem):
        with zipfile.ZipFile(origem) as z:
            for info in z.infolist():
                nome = os.path.basename(info.filename).lower()
                if nome in MIBS and nome not in copiados:
                    with z.open(info) as src, open(os.path.join(destino, nome), "wb") as dst:
                        shutil.copyfileobj(src, dst)
                    copiados.append(nome)
    elif origem.lower().endswith((".mib", ".my", ".txt")):
        nome = os.path.basename(origem).lower()
        shutil.copy(origem, os.path.join(destino, nome if nome in MIBS else os.path.basename(origem)))
        copiados.append(nome)
    else:
        raise ErroImportacao("Use o zip do firmware do NetVX, uma pasta ou o arquivo vr.mib")
    if "vr.mib" not in copiados and not os.path.exists(os.path.join(destino, "vr.mib")):
        raise ErroImportacao("vr.mib não encontrada em " + os.path.basename(origem))
    return copiados


def _instalar_catalogo(pasta_com_ini, destino):
    ini = None
    for raiz, _d, arqs in os.walk(pasta_com_ini):
        for a in arqs:
            if a.lower() == "trap.ini":
                ini = os.path.join(raiz, a)
                break
        if ini:
            break
    if not ini:
        return 0
    os.makedirs(destino, exist_ok=True)
    shutil.copy(ini, os.path.join(destino, "Trap.ini"))
    docs = None
    for raiz, dirs, _a in os.walk(pasta_com_ini):
        if os.path.basename(raiz).lower() == "docs" and "Traps" in dirs:
            docs = os.path.join(raiz, "Traps")
            break
    if docs:
        alvo = os.path.join(destino, "Traps")
        shutil.rmtree(alvo, ignore_errors=True)
        shutil.copytree(docs, alvo)
    return 1


def importar_catalogo(origem=None, destino=CAT_DIR):
    """origem: pacote do Vidiem EM (.tar.gz/.zip) ou pasta. Sem origem, procura o EM no Wine."""
    origem = os.path.expanduser(origem) if origem else EM_WINE
    if not os.path.exists(origem):
        raise ErroImportacao(f"{origem} não existe")
    if os.path.isdir(origem):
        ok = _instalar_catalogo(origem, destino)
    else:
        with tempfile.TemporaryDirectory() as tmp:
            if tarfile.is_tarfile(origem):
                with tarfile.open(origem) as t:
                    membros = [m for m in t.getmembers()
                               if (m.isfile() or m.isdir()) and not m.name.startswith(("/", ".."))
                               and ".." not in m.name.split("/")
                               and (m.name.lower().endswith("trap.ini") or "/docs/traps" in "/" + m.name.lower())]
                    try:
                        t.extractall(tmp, members=membros, filter="data")
                    except TypeError:  # Python < 3.12
                        t.extractall(tmp, members=membros)
            elif zipfile.is_zipfile(origem):
                with zipfile.ZipFile(origem) as z:
                    for n in z.namelist():
                        if (n.lower().endswith("trap.ini") or "/docs/traps/" in "/" + n.lower()) and ".." not in n:
                            z.extract(n, tmp)
            else:
                raise ErroImportacao("Use o pacote do Vidiem EM (.tar.gz ou .zip) ou a pasta de instalação")
            ok = _instalar_catalogo(tmp, destino)
    if not ok:
        raise ErroImportacao("Trap.ini não encontrado em " + os.path.basename(origem))
    return os.path.join(destino, "Trap.ini")


def procurar_firmware():
    """Procura o zip do firmware do NetVX nas pastas comuns (Downloads, Documentos, Área de Trabalho)."""
    casa = os.path.expanduser("~")
    for pasta in ("Downloads", "Transferências", "Documentos", "Documents", "Área de Trabalho", "Desktop", ""):
        p = os.path.join(casa, pasta)
        if not os.path.isdir(p):
            continue
        for a in sorted(os.listdir(p), reverse=True):
            if a.lower().endswith(".zip") and "netvx" in a.lower():
                return os.path.join(p, a)
    return None
