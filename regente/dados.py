# -*- coding: utf-8 -*-
"""Configuracao, cadastro de equipamentos, catalogo de traps e banco de eventos."""
import csv
import json
import os
import re
import sqlite3
import threading
import time
import uuid

from . import snmp

CFG_DIR = os.path.join(os.path.expanduser("~"), ".config", "regente")
DATA_DIR = os.path.join(os.path.expanduser("~"), ".local", "share", "regente")


def migrar_versao_antiga():
    """Quem usou o Vidiem Linux (0.x) continua com cadastro, eventos e MIB."""
    import shutil
    casa = os.path.expanduser("~")
    for velho, novo in ((os.path.join(casa, ".config", "vidiem-linux"), CFG_DIR),
                        (os.path.join(casa, ".local", "share", "vidiem-linux"), DATA_DIR)):
        if os.path.isdir(velho) and not os.path.exists(novo):
            try:
                shutil.copytree(velho, novo, ignore=shutil.ignore_patterns("app"))
            except OSError:
                pass
    cfg = os.path.join(CFG_DIR, "config.json")
    try:
        with open(cfg) as f:
            txt = f.read()
        if "vidiem-linux" in txt:
            with open(cfg, "w") as f:
                f.write(txt.replace("/vidiem-linux/", "/regente/"))
    except OSError:
        pass

TIPOS = {"vr": "NetVX", "dvs": "FlexiCoder DVS", "hdird": "HDIRD", "vrsm": "VRSM", "outro": "Outro (SNMP)"}
SEVERIDADES = {0: "Informativo", 1: "Aviso", 2: "Menor", 3: "Maior", 4: "Crítico"}
SEV_CSS = {0: "sev-info", 1: "sev-warning", 2: "sev-minor", 3: "sev-major", 4: "sev-critical"}
_SEV_TXT = {"informative": 0, "warning": 1, "minor": 2, "major": 3, "critical": 4, "none": 0}


# ------------------------------------------------------------------ config

class Config:
    DEFAULTS = {
        "mib_dir": os.path.join(DATA_DIR, "mibs"),
        "catalogo_dir": os.path.join(DATA_DIR, "catalogo"),
        "porta_traps": 0,          # 0 = 162 com recuo para 10162
        "notificacoes": True,
        "notificar_a_partir": 3,   # severidade minima para notificacao do sistema
        "versao_snmp": "1",
        "tema": "sistema",
    }

    def __init__(self):
        self.path = os.path.join(CFG_DIR, "config.json")
        self.data = dict(self.DEFAULTS)
        try:
            with open(self.path) as f:
                self.data.update(json.load(f))
        except (OSError, ValueError):
            pass

    def __getitem__(self, k):
        return self.data.get(k, self.DEFAULTS.get(k))

    def __setitem__(self, k, v):
        self.data[k] = v
        self.save()

    def save(self):
        os.makedirs(CFG_DIR, exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(self.data, f, indent=2, ensure_ascii=False)
        os.replace(tmp, self.path)


# ------------------------------------------------------------------ equipamentos

class Equipamento:
    CAMPOS = ("id", "nome", "ip", "tipo", "community", "community_escrita", "timeout_cs",
              "retries", "intervalo", "versao", "local", "porta")

    def __init__(self, **kw):
        self.id = kw.get("id") or uuid.uuid4().hex[:10]
        self.nome = kw.get("nome", "")
        self.ip = kw.get("ip", "")
        self.tipo = kw.get("tipo", "vr")
        self.community = kw.get("community", "public")
        self.community_escrita = kw.get("community_escrita", "")
        self.timeout_cs = int(kw.get("timeout_cs", 100))
        self.retries = int(kw.get("retries", 2))
        self.intervalo = int(kw.get("intervalo", 30))
        self.versao = str(kw.get("versao", "1"))
        self.local = kw.get("local", "")
        self.porta = int(kw.get("porta", 161) or 161)
        self.backup = None  # Backup aberto (equipamento virtual, somente leitura)

    def to_dict(self):
        return {k: getattr(self, k) for k in self.CAMPOS}

    @property
    def tipo_nome(self):
        return TIPOS.get(self.tipo, self.tipo)

    def cliente(self):
        return snmp.Client(self.ip, self.community, self.community_escrita or None, self.versao,
                           port=self.porta, timeout=max(self.timeout_cs, 20) / 100.0, retries=self.retries)


class Cadastro:
    def __init__(self):
        self.path = os.path.join(CFG_DIR, "equipamentos.json")
        self.itens = []
        try:
            with open(self.path) as f:
                self.itens = [Equipamento(**d) for d in json.load(f)]
        except (OSError, ValueError):
            pass

    def save(self):
        os.makedirs(CFG_DIR, exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w") as f:
            json.dump([e.to_dict() for e in self.itens], f, indent=2, ensure_ascii=False)
        os.replace(tmp, self.path)

    def por_id(self, i):
        return next((e for e in self.itens if e.id == i), None)

    def por_ip(self, ip):
        return next((e for e in self.itens if e.ip == ip), None)

    def add(self, e):
        self.itens.append(e)
        self.save()

    def remove(self, e):
        self.itens = [x for x in self.itens if x.id != e.id]
        self.save()

    def importar_em(self, pasta):
        """Importa os arquivos de Data/Devices do Vidiem EM (Windows ou Wine)."""
        novos = 0
        if os.path.isdir(os.path.join(pasta, "Devices")):
            pasta = os.path.join(pasta, "Devices")
        elif os.path.isdir(os.path.join(pasta, "Data", "Devices")):
            pasta = os.path.join(pasta, "Data", "Devices")
        for fn in sorted(os.listdir(pasta)):
            p = os.path.join(pasta, fn)
            if not os.path.isfile(p):
                continue
            d = {}
            try:
                with open(p, encoding="latin-1", newline="") as f:
                    for row in csv.reader(f):
                        if len(row) >= 2:
                            d[row[0]] = row[1]
            except (OSError, csv.Error):
                continue
            if "ipAddr" not in d:
                continue
            if self.por_ip(d["ipAddr"]):
                continue
            self.itens.append(Equipamento(
                nome=d.get("name", fn), ip=d["ipAddr"], tipo=d.get("type", "vr"),
                community=d.get("snmpCommunity", "public"),
                timeout_cs=int(d.get("snmpTimeout", 100) or 100),
                retries=int(d.get("snmpRetries", 2) or 2),
                intervalo=int(d.get("snmpPollInterval", 30) or 30)))
            novos += 1
        if novos:
            self.save()
        return novos


# ------------------------------------------------------------------ catalogo de traps

class EntradaTrap:
    __slots__ = ("oid", "severidade", "mensagem", "html", "autoack", "nome", "descricao", "tipo")

    def __init__(self, oid):
        self.oid = oid
        self.severidade = None
        self.mensagem = ""
        self.html = ""
        self.autoack = ""
        self.nome = ""
        self.descricao = ""
        self.tipo = "evento"


class Catalogo:
    """Junta o Trap.ini do Vidiem EM (mensagens/severidade/autoack/ajuda) com a MIB."""

    def __init__(self, mib=None, pasta=None):
        self.mib = mib
        self.pasta = pasta
        self.itens = {}
        if pasta and os.path.isfile(os.path.join(pasta, "Trap.ini")):
            self._ler_ini(os.path.join(pasta, "Trap.ini"))
        if mib:
            for nd in mib.nodes.values():
                if nd.kind == "notification" and nd.oid:
                    e = self.itens.get(nd.oid) or EntradaTrap(nd.oid)
                    e.nome = nd.name
                    e.descricao = " ".join(nd.description.split())
                    if not e.mensagem:
                        e.mensagem = e.descricao
                    self.itens[nd.oid] = e
        for e in self.itens.values():
            e.tipo = self._tipo(e)

    def _ler_ini(self, path):
        cur = None
        with open(path, encoding="latin-1") as f:
            for line in f:
                line = line.strip()
                if "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k = k.strip().lower()
                if k == "trap":
                    try:
                        oid = tuple(int(x) for x in v.strip().strip(".").split("."))
                    except ValueError:
                        cur = None
                        continue
                    cur = self.itens.setdefault(oid, EntradaTrap(oid))
                elif cur is None:
                    continue
                elif k == "severity":
                    cur.severidade = v.strip()
                elif k == "message":
                    cur.mensagem = v.strip()
                elif k == "html":
                    cur.html = v.strip().replace("\\", "/")
                elif k == "autoack":
                    cur.autoack = v.strip()

    @staticmethod
    def _tipo(e):
        n = e.nome or ""
        if e.autoack or n.endswith("Clear") or " Clear " in f" {e.mensagem} ":
            return "clear"
        if n.endswith("Raise") or " Raise " in f" {e.mensagem} ":
            return "raise"
        if e.severidade and e.severidade.lower() not in ("informative", "") and not e.severidade.startswith("$"):
            return "raise"
        if e.severidade and e.severidade.startswith("$"):
            return "raise"
        return "evento"

    def entrada(self, oid):
        return self.itens.get(tuple(oid))

    def caminho_html(self, e):
        if not e or not e.html or not self.pasta:
            return None
        p = os.path.join(self.pasta, "Traps", e.html)
        if os.path.isfile(p):
            return p
        # o Windows ignora maiusculas/minusculas; procura assim
        base = os.path.join(self.pasta, "Traps")
        cur = base
        for part in e.html.split("/"):
            try:
                hit = next((x for x in os.listdir(cur) if x.lower() == part.lower()), None)
            except OSError:
                return None
            if not hit:
                return None
            cur = os.path.join(cur, hit)
        return cur

    # -------------------------------------------------------------- interpretacao
    def interpretar(self, trap):
        """trap: dict do TrapReceiver. Devolve dict pronto para o banco."""
        oid = trap["trapoid"]
        e = self.entrada(oid)
        vbs = trap["varbinds"]
        textos = []
        for o, t, v in vbs:
            nd = self.mib.lookup(o)[0] if self.mib else None
            textos.append(self.mib.format_value(nd, t, v) if self.mib else
                          (v.decode("latin-1", "replace") if isinstance(v, bytes) else str(v)))
        crus = [v.decode("latin-1", "replace") if isinstance(v, bytes) else
                ".".join(map(str, v)) if isinstance(v, tuple) else str(v) for o, t, v in vbs]

        def sub(m):
            i = int(m.group(1)) - 1
            return textos[i] if 0 <= i < len(textos) else ""
        if e:
            msg = re.sub(r"\$(\d+)", sub, e.mensagem) if e.mensagem else e.nome
            sev_txt = e.severidade or ""
            if sev_txt.startswith("$"):
                i = int(sev_txt[1:]) - 1
                v = vbs[i][2] if 0 <= i < len(vbs) else 0
                sev = int(v) if isinstance(v, int) and 0 <= v <= 4 else 2
            elif sev_txt:
                sev = _SEV_TXT.get(sev_txt.lower(), 2)
            else:
                n = e.nome or ""
                sev = 0 if e.tipo != "raise" else (3 if "Flt" in n else 2 if "Deg" in n else 2)
            tipo, nome = e.tipo, e.nome
        else:
            nome = self.mib.oid_name(oid) if self.mib else ".".join(map(str, oid))
            msg = nome + (": " + ", ".join(textos) if textos else "")
            sev, tipo = 1, "evento"
        msg = " ".join(msg.split())
        return {"ts": trap.get("time", time.time()), "ip": trap["source"],
                "trapoid": ".".join(map(str, oid)), "nome": nome, "severidade": sev, "tipo": tipo,
                "mensagem": msg, "vars": crus, "entrada": e}


# ------------------------------------------------------------------ banco de eventos

class Eventos:
    def __init__(self, path=None):
        os.makedirs(DATA_DIR, exist_ok=True)
        self.path = path or os.path.join(DATA_DIR, "eventos.db")
        self.lock = threading.Lock()
        self.db = sqlite3.connect(self.path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS eventos(
            id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, ip TEXT, equipamento TEXT,
            trapoid TEXT, nome TEXT, severidade INTEGER, tipo TEXT, mensagem TEXT, vars TEXT,
            reconhecido INTEGER DEFAULT 0, reconhecido_ts REAL, reconhecido_por TEXT,
            limpo_por INTEGER, html TEXT);
        CREATE INDEX IF NOT EXISTS ix_ativos ON eventos(tipo, reconhecido);
        CREATE INDEX IF NOT EXISTS ix_ts ON eventos(ts);
        """)
        self.db.commit()

    def registrar(self, ev, equipamento, catalogo):
        """Grava o evento e aplica o reconhecimento automatico dos 'clear'. Devolve (id, limpos)."""
        e = ev.get("entrada")
        html = catalogo.caminho_html(e) if catalogo else None
        with self.lock:
            cur = self.db.execute(
                "INSERT INTO eventos(ts,ip,equipamento,trapoid,nome,severidade,tipo,mensagem,vars,html) "
                "VALUES(?,?,?,?,?,?,?,?,?,?)",
                (ev["ts"], ev["ip"], equipamento, ev["trapoid"], ev["nome"], ev["severidade"], ev["tipo"],
                 ev["mensagem"], json.dumps(ev["vars"], ensure_ascii=False), html))
            novo = cur.lastrowid
            if ev["tipo"] in ("clear", "evento") and ev["tipo"] != "raise":
                eventos_limpos = self._autoack(novo, ev, e)
            else:
                eventos_limpos = []
            if ev["tipo"] != "raise":
                self.db.execute("UPDATE eventos SET reconhecido=1, reconhecido_ts=?, reconhecido_por='auto' "
                                "WHERE id=?", (time.time(), novo))
            self.db.commit()
        return novo, eventos_limpos

    def _autoack(self, novo, ev, e):
        """Autoack=a,id:b -> reconhece o raise 'id' cujo var b == meu var a.
        Sem Trap.ini: usa trapVarRaiseSeq (var 2) == trapVarSeq (var 1) do raise."""
        regras = []
        if e and e.autoack:
            for parte in e.autoack.split(";"):
                m = re.match(r"\s*(\d+)\s*,\s*(\d+)\s*:\s*(\d+)", parte)
                if m:
                    regras.append((int(m.group(1)), int(m.group(2)), int(m.group(3))))
        elif e and e.tipo == "clear" and e.nome.endswith("Clear"):
            regras.append((2, None, 1))
        if not regras:
            return []
        prefixo = ev["trapoid"].rsplit(".", 1)[0]
        limpos = []
        for a, ident, b in regras:
            if a - 1 >= len(ev["vars"]):
                continue
            alvo = ev["vars"][a - 1]
            if ident is not None:
                q = self.db.execute("SELECT id, vars FROM eventos WHERE ip=? AND trapoid=? AND tipo='raise' "
                                    "AND reconhecido=0", (ev["ip"], f"{prefixo}.{ident}"))
            else:
                q = self.db.execute("SELECT id, vars FROM eventos WHERE ip=? AND tipo='raise' AND reconhecido=0 "
                                    "AND trapoid LIKE ?", (ev["ip"], prefixo + ".%"))
            for row in q.fetchall():
                vs = json.loads(row["vars"] or "[]")
                if b - 1 < len(vs) and vs[b - 1] == alvo:
                    self.db.execute("UPDATE eventos SET reconhecido=1, reconhecido_ts=?, reconhecido_por='auto', "
                                    "limpo_por=? WHERE id=?", (time.time(), novo, row["id"]))
                    limpos.append(row["id"])
        return limpos

    def interno(self, ip, equipamento, nome, mensagem, sev, tipo):
        """Eventos gerados pelo proprio app (ex.: perda de comunicacao)."""
        with self.lock:
            if tipo == "clear":
                self.db.execute("UPDATE eventos SET reconhecido=1, reconhecido_ts=?, reconhecido_por='auto' "
                                "WHERE ip=? AND nome=? AND tipo='raise' AND reconhecido=0",
                                (time.time(), ip, nome))
            cur = self.db.execute(
                "INSERT INTO eventos(ts,ip,equipamento,trapoid,nome,severidade,tipo,mensagem,vars,reconhecido) "
                "VALUES(?,?,?,?,?,?,?,?,?,?)", (time.time(), ip, equipamento, "app", nome, sev, tipo, mensagem,
                                                "[]", 0 if tipo == "raise" else 1))
            self.db.commit()
            return cur.lastrowid

    def tem_ativo(self, ip, nome):
        with self.lock:
            return self.db.execute("SELECT 1 FROM eventos WHERE ip=? AND nome=? AND tipo='raise' AND reconhecido=0",
                                   (ip, nome)).fetchone() is not None

    def reconhecer(self, ids, usuario):
        with self.lock:
            self.db.executemany("UPDATE eventos SET reconhecido=1, reconhecido_ts=?, reconhecido_por=? WHERE id=?",
                                [(time.time(), usuario, i) for i in ids])
            self.db.commit()

    def ativos(self, ip=None):
        with self.lock:
            q = "SELECT * FROM eventos WHERE tipo='raise' AND reconhecido=0"
            args = ()
            if ip:
                q += " AND ip=?"
                args = (ip,)
            return [dict(r) for r in self.db.execute(q + " ORDER BY severidade DESC, ts DESC", args)]

    def historico(self, texto="", ip=None, limite=1000, desde=None):
        q = "SELECT * FROM eventos WHERE 1=1"
        args = []
        if ip:
            q += " AND ip=?"
            args.append(ip)
        if desde:
            q += " AND ts>=?"
            args.append(desde)
        if texto:
            q += " AND (mensagem LIKE ? OR equipamento LIKE ? OR ip LIKE ? OR nome LIKE ?)"
            args += [f"%{texto}%"] * 4
        q += " ORDER BY ts DESC LIMIT ?"
        args.append(limite)
        with self.lock:
            return [dict(r) for r in self.db.execute(q, args)]

    def contagem(self):
        with self.lock:
            rows = self.db.execute("SELECT ip, severidade, COUNT(*) n FROM eventos WHERE tipo='raise' "
                                   "AND reconhecido=0 GROUP BY ip, severidade").fetchall()
        out = {}
        for r in rows:
            out.setdefault(r["ip"], {})[r["severidade"]] = r["n"]
        return out

    def exportar_csv(self, path, linhas):
        with open(path, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f, delimiter=";")
            w.writerow(["Data/hora", "Equipamento", "IP", "Severidade", "Tipo", "Mensagem", "Reconhecido",
                        "Reconhecido por", "Trap"])
            for r in linhas:
                w.writerow([time.strftime("%d/%m/%Y %H:%M:%S", time.localtime(r["ts"])), r["equipamento"], r["ip"],
                            SEVERIDADES.get(r["severidade"], ""), r["tipo"], r["mensagem"],
                            "sim" if r["reconhecido"] else "não", r["reconhecido_por"] or "", r["nome"]])
