# -*- coding: utf-8 -*-
"""Backups .vr do Harris Vidiem EM (configuracao do NetVX em texto).

Formato:
    ## device -- #1 NETVX 01 ##
    ## Date and Time:  Thursday, July 03, 2025,  11:14:09
    ## Firmware Version: 8.4.5
    ## Configuration:
    sys/ctl/NtpAddr=192.168.101.1            -> cfgSysCtlNtpAddr.0
    slot.3/enc.1/vid/Aspect=aspect-16x9       -> cfgSlotEncVidAspect.3.1
    sys/xc.2/SSlot=15                         -> cfgSysXcSSlot.2
    ...
    ## Alarms and Status:
    sys/gen/Version=8.4.7                     -> statSysGenVersion.0

Os valores enumerados vem pelo nome (major, enable...). Linhas como
"slot.1/ip/Vc=initialize" sao instrucoes do EM (limpar a tabela antes de
restaurar) e nao correspondem a objetos da MIB.
"""
import itertools
import json
import os
import re
import socket
import time

from . import snmp

_SEG = re.compile(r"^([A-Za-z][A-Za-z0-9]*)\.(\d+)$")
TEMPLATES_ARQ = os.path.join(os.path.dirname(__file__), "vr_templates.json")


class Linha:
    __slots__ = ("chave", "valor", "secao", "node", "indice", "nota")

    def __init__(self, chave, valor, secao):
        self.chave, self.valor, self.secao = chave, valor, secao
        self.node = None
        self.indice = ()
        self.nota = ""

    @property
    def oid(self):
        if self.node is None:
            return None
        return self.node.oid + (self.indice if self.node.kind == "column" else (0,))


class Backup:
    def __init__(self, caminho=None):
        self.caminho = caminho
        self.dispositivo = ""
        self.data = ""
        self.firmware = ""
        self.linhas = []

    @property
    def nome_arquivo(self):
        return os.path.basename(self.caminho or "")

    def config(self):
        return [ln for ln in self.linhas if ln.secao == "cfg"]

    @property
    def data_br(self):
        """'Thursday, July 03, 2025,  11:14:09' -> '03/07/2025 11:14'."""
        meses = ["january", "february", "march", "april", "may", "june", "july", "august", "september",
                 "october", "november", "december"]
        p = self.data.replace(",", " ").lower().split()  # sem strptime: o GTK troca o locale
        try:
            mes = meses.index(p[1]) + 1
            hh, mm = p[4].split(":")[:2]
            return f"{int(p[2]):02d}/{mes:02d}/{int(p[3])} {hh}:{mm}"
        except (IndexError, ValueError):
            return self.data or "sem data"

    def mapeadas(self):
        return [ln for ln in self.linhas if ln.node is not None]

    def nao_mapeadas(self):
        return [ln for ln in self.linhas if ln.node is None]


# ------------------------------------------------------------------ leitura

def ler(caminho, mib):
    b = Backup(caminho)
    secao = "cfg"
    with open(caminho, encoding="latin-1") as f:
        for raw in f:
            ln = raw.rstrip("\r\n")
            if ln.startswith("##"):
                t = ln.strip("# ").strip()
                if t.startswith("device --"):
                    b.dispositivo = t[len("device --"):].rstrip("# ").strip()
                elif t.startswith("Date and Time:"):
                    b.data = t.split(":", 1)[1].strip()
                elif t.startswith("Firmware Version:"):
                    b.firmware = t.split(":", 1)[1].strip()
                elif t.startswith("Alarms and Status"):
                    secao = "stat"
                elif t.startswith("Configuration"):
                    secao = "cfg"
                elif t.startswith("Regente"):
                    secao = "mib"
                continue
            if "=" not in ln or ln.startswith("#"):
                continue
            k, v = ln.split("=", 1)
            b.linhas.append(Linha(k.strip(), v, secao))
    mapear(b, mib)
    return b


class Mapeador:
    """Traduz chaves .vr em (node, indice) da MIB."""

    def __init__(self, mib):
        self.mib = mib
        self.low = {n.lower(): n for n in mib.nodes}
        self.cache = {}

    def _achar(self, nome):
        n = self.low.get(nome.lower())
        nd = self.mib.nodes.get(n) if n else None
        return nd if nd is not None and nd.kind in ("scalar", "column") else None

    def resolver(self, chave, secao):
        segs = chave.split("/")
        nomes, idx, indexados = [], [], []
        for i, s in enumerate(segs):
            m = _SEG.match(s)
            if m:
                nomes.append(m.group(1))
                idx.append(int(m.group(2)))
                indexados.append(i)
            else:
                nomes.append(s)
        padrao = "/".join(re.sub(r"\.\d+$", ".#", s) for s in segs)
        padrao = (secao, padrao)
        if padrao in self.cache:
            n = self.cache[padrao]
            nd = self.mib.nodes.get(n) if n else None
            return nd, tuple(idx)
        prefixos = ["alm"] if nomes[0] == "alm" else [secao, "cfg" if secao == "stat" else "stat"]
        corpo = nomes[1:] if nomes[0] in ("alm",) else nomes
        nd = None
        for pre in prefixos:
            base = [] if pre == "alm" else [pre]
            # 1) direto
            nd = self._achar("".join(base + corpo))
            if nd:
                break
            # 2) sem segmentos so-de-indice (ex.: vbi/fld.N/lin.N -> VbiLin)
            cand_idx = [i for i in indexados if i > 0 and i < len(segs) - 1]
            for r in range(1, len(cand_idx) + 1):
                for tira in itertools.combinations(cand_idx, r):
                    nd = self._achar("".join(base + [c for j, c in enumerate(corpo) if j not in tira]))
                    if nd:
                        break
                if nd:
                    break
            if nd:
                break
            # 3) coluna renomeada (ex.: PortLow -> DestPortLow): mesma tabela, sufixo igual
            grupo = "".join(base + corpo[:-1]).lower()
            col = corpo[-1].lower()
            achados = [n for lo, n in self.low.items() if lo.startswith(grupo) and lo.endswith(col)
                       and self.mib.nodes[n].kind in ("scalar", "column")
                       and len(lo) - len(grupo) <= len(col) + 12]
            if len(achados) == 1:
                nd = self.mib.nodes[achados[0]]
                break
        if nd is not None and nd.kind == "column":
            precisa = len(self.mib.index_columns(self.mib.nodes[nd.parent]))
            if precisa != len(idx):
                nd = None
        elif nd is not None and idx:
            nd = None
        self.cache[padrao] = nd.name if nd else None
        return nd, tuple(idx)


def mapear(b, mib):
    mp = Mapeador(mib)
    for ln in b.linhas:
        if ln.chave.startswith("mib:"):
            nome, *idx = ln.chave[4:].split(".")
            nd = mib.get(nome)
            ln.secao = "stat" if nome.startswith("stat") else "cfg"
            if nd is not None and nd.kind in ("scalar", "column") and all(x.isdigit() for x in idx):
                ln.node, ln.indice = nd, tuple(int(x) for x in idx)
            else:
                ln.nota = "sem correspondência na MIB carregada"
            continue
        if ln.valor == "initialize" and not _SEG.match(ln.chave.split("/")[-1]) and \
                ln.chave.split("/")[-1][:1].isupper() and ln.chave.count("/") <= 2:
            ln.nota = "instrução do EM (limpar tabela ao restaurar)"
        nd, idx = mp.resolver(ln.chave, ln.secao)
        if nd is not None and not ln.nota:
            ln.node, ln.indice = nd, idx
        elif not ln.nota:
            ln.nota = "sem correspondência na MIB carregada"


# ------------------------------------------------------------------ valores

def _escala(nd):
    """Fator entre o valor da MIB e o que o EM mostra (Mbps, MHz, dB)."""
    u = (nd.units or "").strip().lower()
    if u == "bps" or (not u and nd.base == "uint" and nd.name.endswith("Rate")):
        return 1_000_000
    if u == "hz":
        return 1_000_000
    if u == "0.1 db":
        return 10
    if not u and nd.base in ("int", "uint") and nd.name.endswith("Preroll"):
        return 1000  # ms no agente, segundos com 3 casas no EM
    return None


def _curto(nome):
    """'aspect-16x9' -> '16x9', 'inner-2-3' -> '2/3', 'mod-qpsk' -> 'qpsk'."""
    m = re.search(r"(\d+)-(\d+)$", nome)
    if m and not re.search(r"\d+-\d+-\d+$", nome):
        return f"{m.group(1)}/{m.group(2)}"
    return nome.split("-", 1)[1] if "-" in nome else nome


def _enum_por_texto(nd, v):
    vl = v.strip().lower()
    for k, n in nd.enums.items():
        if str(n).lower() == vl:
            return k
    cands = [k for k, n in sorted(nd.enums.items()) if _curto(str(n)).lower() == vl or
             str(n).lower().endswith("-" + vl.replace("/", "-"))]
    if cands:
        return cands[0]
    if re.fullmatch(r"-?\d+", vl):
        return int(vl)
    raise ValueError(f"'{v}' não é uma opção de {nd.name}")


def para_snmp(ln):
    """Converte o texto do .vr em (tag, valor) SNMP. ValueError se nao der."""
    nd, v = ln.node, ln.valor
    if nd.enums:
        return snmp.INT, _enum_por_texto(nd, v)
    b = nd.base
    if b in ("int", "uint", "counter", "timeticks"):
        tag = {"int": snmp.INT, "timeticks": snmp.TIMETICKS}.get(b, snmp.GAUGE32)
        t = v.strip()
        if not t:
            return tag, 0
        if re.fullmatch(r"-?\d+", t):
            return tag, int(t)
        if re.fullmatch(r"-?\d+\.\d+", t):
            esc = _escala(nd)
            if esc:
                return tag, int(round(float(t) * esc))
            if float(t) == int(float(t)):
                return tag, int(float(t))
        raise ValueError(f"'{v}' não é um número válido para {nd.name}")
    if b == "ip":
        try:
            return snmp.IPADDR, socket.inet_aton(v.strip() or "0.0.0.0")
        except OSError:
            raise ValueError(f"'{v}' não é um IP")
    if b == "oid":
        return snmp.OID, tuple(int(x) for x in v.strip(".").split(".")) if v else (0, 0)
    if b == "mac" and re.fullmatch(r"([0-9A-Fa-f]{2}[:\- ]?)*", v):
        return snmp.OCTETS, bytes.fromhex(re.sub(r"[:\- ]", "", v))
    return snmp.OCTETS, v.encode("latin-1", "replace")


def para_texto(nd, tag, val, fmt=None):
    """Valor SNMP -> texto no estilo do .vr (fmt vem dos modelos aprendidos)."""
    fmt = fmt or {}
    if val is None:
        return ""
    if nd is not None and nd.enums and isinstance(val, int):
        vistos = fmt.get("enum")
        if vistos and str(val) in vistos:
            return vistos[str(val)]
        nome = nd.enums.get(val, str(val))
        return _curto(nome) if fmt.get("curto") else nome
    if fmt.get("dec") is not None and isinstance(val, int) and nd is not None and _escala(nd):
        return f"{val / _escala(nd):.{fmt['dec']}f}"
    if tag == snmp.IPADDR and isinstance(val, (bytes, bytearray)) and len(val) == 4:
        return socket.inet_ntoa(bytes(val))
    if tag == snmp.OID:
        return ".".join(map(str, val))
    if isinstance(val, (bytes, bytearray)):
        if nd is not None and nd.base == "mac":
            return ":".join(f"{x:02x}" for x in val)
        return bytes(val).decode("latin-1")
    return str(val)


def iguais(nd, a, b):
    """Compara dois (tag, valor) ignorando diferencas de tipo irrelevantes."""
    if a is None or b is None:
        return a is b
    return para_texto(nd, *a) == para_texto(nd, *b)


# ------------------------------------------------------------------ gravacao (.vr a partir do equipamento)

def carregar_templates():
    try:
        with open(TEMPLATES_ARQ) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {"ordem": [], "mapa": {}}


def aprender_templates(backup):
    """Gera {node: 'slot.{0}/enc.{1}/vid/Aspect'} e o formato dos valores a partir de um backup real."""
    mapa, ordem, fmt = {}, [], {}
    for ln in backup.linhas:
        if ln.node is None:
            continue
        nd = ln.node
        chave_f = f"{ln.secao}:{nd.name}"
        if nd.enums:
            try:
                k = _enum_por_texto(nd, ln.valor)
                f = fmt.setdefault(chave_f, {})
                f.setdefault("enum", {})[str(k)] = ln.valor
                if ln.valor.lower() != str(nd.enums.get(k, "")).lower():
                    f["curto"] = True
            except ValueError:
                pass
        elif re.fullmatch(r"-?\d+\.(\d+)", ln.valor.strip()):
            fmt.setdefault(chave_f, {})["dec"] = len(ln.valor.strip().split(".")[1])
        k = (ln.secao, ln.node.name)
        if f"{k[0]}:{k[1]}" in mapa:
            continue
        cont = iter(range(99))
        tpl = re.sub(r"\.(\d+)(?=/|$)", lambda m: ".{" + str(next(cont)) + "}", ln.chave)
        mapa[f"{k[0]}:{k[1]}"] = tpl
        ordem.append(f"{k[0]}:{k[1]}")
    return {"ordem": ordem, "mapa": mapa, "fmt": fmt}


def chave_para(nd, indice, secao, tpls):
    t = tpls["mapa"].get(f"{secao}:{nd.name}")
    if t:
        try:
            return t.format(*indice)
        except IndexError:
            pass
    return None  # sem modelo: vai para a secao do Regente com o nome da MIB


def chave_mib(nd, indice):
    return "mib:" + nd.name + "".join(f".{i}" for i in indice)


def escrever(caminho, dispositivo, firmware, valores_cfg, valores_stat, mib):
    """valores_*: lista de (node, indice, tag, valor). Escreve no formato do EM (CRLF)."""
    tpls = carregar_templates()
    pos = {k: i for i, k in enumerate(tpls["ordem"])}

    prefixo_pos = {}
    for i, k in enumerate(tpls["ordem"]):
        prefixo_pos.setdefault(tpls["mapa"][k].rsplit("/", 1)[0], i)

    extras = []

    def linhas(vals, secao):
        out = []
        for nd, idx, tag, val in vals:
            chave = chave_para(nd, idx, secao, tpls)
            if chave is None:
                extras.append(((secao, nd.name, tuple(idx)), f"{chave_mib(nd, idx)}={para_texto(nd, tag, val)}"))
                continue
            p = pos.get(f"{secao}:{nd.name}", 10 ** 6)
            pref = tpls["mapa"].get(f"{secao}:{nd.name}", chave).rsplit("/", 1)[0]
            f = tpls.get("fmt", {}).get(f"{secao}:{nd.name}")
            out.append(((prefixo_pos.get(pref, p), tuple(idx), p), f"{chave}={para_texto(nd, tag, val, f)}"))
        out.sort(key=lambda x: x[0])
        return [t for _, t in out]
    agora = time.localtime()
    dias = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
    meses = ["January", "February", "March", "April", "May", "June", "July", "August", "September",
             "October", "November", "December"]
    data = f"{dias[agora.tm_wday]}, {meses[agora.tm_mon - 1]} {agora.tm_mday:02d}, {agora.tm_year},  " \
           f"{agora.tm_hour:02d}:{agora.tm_min:02d}:{agora.tm_sec:02d}"
    txt = ["", f"## device -- {dispositivo} ##", f"## Date and Time:  {data}", f"## Firmware Version: {firmware}",
           "## Configuration:", ""] + linhas(valores_cfg, "cfg") + ["", "## Alarms and Status:", ""] + \
        linhas(valores_stat, "stat") + [""]
    if extras:
        extras.sort(key=lambda x: x[0])
        txt += ["## Regente: objetos da MIB sem chave conhecida no Vidiem EM:", ""] + [t for _, t in extras] + [""]
    with open(caminho, "w", encoding="latin-1", newline="\r\n") as f:
        f.write("\n".join(txt))


# ------------------------------------------------------------------ backup como "equipamento virtual"

def iniciar_agente(backup, mib):
    """Sobe um agente SNMP local (somente leitura) servindo os valores do backup.
    Devolve (porta, parar)."""
    import threading
    from .simulador import Agent

    class AgenteBackup(Agent):
        def __init__(self):  # noqa: D401 - nao chama o _build do simulador
            self.mib = mib
            self.name = backup.dispositivo
            self.ro = b"public"
            self.rw = os.urandom(12)  # ninguem acerta: SET sempre recusado
            self.data = {}
            self.lock = threading.Lock()
            self.start = time.time()
            self.seq = 0
            self.alarms = {}
            for ln in backup.mapeadas():
                if ln.secao == "stat" and ln.oid in self.data:
                    continue  # o status repete a configuracao; vale a da configuracao
                try:
                    tag, val = para_snmp(ln)
                except ValueError:
                    continue
                self.data[ln.oid] = [tag, val, ln.node]
            self._sort()

    ag = AgenteBackup()
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("127.0.0.1", 0))
    s.settimeout(0.5)
    parar = threading.Event()

    def laco():
        while not parar.is_set():
            try:
                data, addr = s.recvfrom(65535)
            except socket.timeout:
                continue
            except OSError:
                break
            r = ag.handle(data)
            if r:
                s.sendto(r, addr)
        s.close()
    threading.Thread(target=laco, daemon=True, name="backup-vr").start()
    return s.getsockname()[1], parar, ag


# ------------------------------------------------------------------ leitura completa de um equipamento

def ler_configuracao(cli, mib, ler_tabela, progresso=None, cancel=None):
    """Le toda a configuracao (cfg) e o status que entra no .vr.
    Devolve (cfg, stat) como listas de (node, indice, tag, valor)."""
    tpls = carregar_templates()
    stat_nomes = {k.split(":", 1)[1] for k in tpls["mapa"] if k.startswith("stat:")}
    grupos = []
    for raiz in ("cfg", "stat"):
        r = mib.get(raiz)
        if r:
            grupos += [(raiz, mib.nodes[c]) for c in r.children]
    out = {"cfg": [], "stat": []}
    for n, (raiz, g) in enumerate(grupos):
        if cancel and cancel.is_set():
            break
        if progresso:
            progresso(n, len(grupos), g.name)
        filhos = [mib.nodes[c] for c in g.children]
        esc = [x for x in filhos if x.kind == "scalar" and x.readable and (raiz == "cfg" or x.name in stat_nomes)]
        for i in range(0, len(esc), 12):
            lote = esc[i:i + 12]
            try:
                vbs = cli.get([x.oid + (0,) for x in lote])
            except snmp.SnmpPduError:
                vbs = []
                for x in lote:
                    try:
                        vbs.append(cli.get_one(x.oid + (0,)))
                    except snmp.SnmpPduError:
                        vbs.append(None)
            for x, vb in zip(lote, vbs):
                if vb and vb[1] not in (snmp.NOSUCHOBJECT, snmp.NOSUCHINSTANCE, snmp.ENDOFMIB):
                    out[raiz].append((x, (), vb[1], vb[2]))
        for tb in [x for x in filhos if x.kind == "table" and x.children]:
            row, cols = mib.columns(tb.name)
            cols = [c for c in cols if c.readable and (raiz == "cfg" or c.name in stat_nomes)]
            if not cols:
                continue
            for suf, cel in ler_tabela(cli, [c.oid for c in cols]).items():
                for c in cols:
                    if c.oid in cel:
                        out[raiz].append((c, suf, cel[c.oid][0], cel[c.oid][1]))
    return out["cfg"], out["stat"]


# ------------------------------------------------------------------ comparacao backup x equipamento

class Diferenca:
    __slots__ = ("linha", "atual", "novo", "ausente")

    def __init__(self, linha, atual, novo):
        self.linha = linha
        self.atual = atual      # (tag, valor) no equipamento, ou None se a linha da tabela nao existe
        self.novo = novo        # (tag, valor) do backup
        self.ausente = atual is None


def restauravel(ln):
    """Linhas que podem voltar por SET simples (sem criar/apagar linhas de tabela)."""
    nd = ln.node
    if nd is None or ln.secao != "cfg" or ln.nota or not nd.writable:
        return False
    if nd.name.endswith("RowState") or nd.name.startswith("cfgSysXc"):
        return False  # criacao de linhas e cross-conexoes vao pela aba Conexoes
    return True


def comparar(backup, cli, progresso=None, cancel=None, lote=20):
    """Le no equipamento cada valor restauravel do backup e devolve as diferencas."""
    alvos = []
    for ln in backup.mapeadas():
        if not restauravel(ln):
            continue
        try:
            alvos.append((ln, para_snmp(ln)))
        except ValueError:
            continue
    difs = []
    for i in range(0, len(alvos), lote):
        if cancel and cancel.is_set():
            break
        if progresso:
            progresso(i, len(alvos))
        parte = alvos[i:i + lote]
        try:
            vbs = cli.get([ln.oid for ln, _ in parte])
        except snmp.SnmpPduError:
            vbs = []
            for ln, _ in parte:
                try:
                    vbs.append(cli.get_one(ln.oid))
                except snmp.SnmpPduError:
                    vbs.append(None)
        for (ln, novo), vb in zip(parte, vbs):
            if vb is None or vb[1] in (snmp.NOSUCHOBJECT, snmp.NOSUCHINSTANCE, snmp.ENDOFMIB):
                difs.append(Diferenca(ln, None, novo))
            elif not iguais(ln.node, (vb[1], vb[2]), novo):
                difs.append(Diferenca(ln, (vb[1], vb[2]), novo))
    return difs, len(alvos)
