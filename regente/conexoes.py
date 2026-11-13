# -*- coding: utf-8 -*-
"""Cross-conexoes do NetVX (cfgSysXcTable): leitura das origens/destinos e
das conexoes, e as sequencias de SET para criar, apagar e alterar.

Modelo (vr.mib + manual do Vidiem EM, cap. 3.15, 5 e 7.2):
  - origem = encoder ou VC; destino = decoder ou VC. "Canal" = indice do
    encoder/decoder/VC dentro do slot (VCs de demux e mux dividem a numeracao);
  - criar: rowState=create, depois as colunas, depois rowState=active
    (ou backup, para conexao reserva com papel revertive/secondary);
  - apagar: rowState=destroy; so o tag muda com a conexao ativa;
  - ate 8 conexoes por origem; no maximo uma reserva por destino.
"""
from . import snmp

ESTADOS = {0: "inativa", 1: "ativa", 2: "criando", 3: "apagando", 4: "nova", 5: "reserva"}
PAPEIS = {0: "principal", 1: "reserva revertiva", 2: "reserva secundária"}
MAX_POR_ORIGEM = 8
XC_COLS = ("cfgSysXcTag", "cfgSysXcSSlot", "cfgSysXcSChan", "cfgSysXcDSlot", "cfgSysXcDChan",
           "cfgSysXcRowState", "cfgSysXcRole")

# tabela -> (tipo, colunas lidas)
FONTES = {
    "enc": ("cfgSlotEncPgm", ("cfgSlotEncPgmTag", "cfgSlotEncPgmName")),
    "dec": ("cfgSlotDecPgm", ("cfgSlotDecPgmTag", "cfgSlotDecPgmProgNum")),
    "atm": ("cfgSlotAtmVc", ("cfgSlotAtmVcTag", "cfgSlotAtmVcFunction", "cfgSlotAtmVcTxRate",
                             "cfgSlotAtmVcRxRate", "cfgSlotAtmVcRowState")),
    "ip": ("cfgSlotIpVc", ("cfgSlotIpVcTag", "cfgSlotIpVcFunction", "cfgSlotIpVcRowState")),
    "dx": ("cfgSlotMuxDxVc", ("cfgSlotMuxDxVcTag", "cfgSlotMuxDxVcFunction", "cfgSlotMuxDxVcRowState")),
    "mx": ("cfgSlotMuxMxVc", ("cfgSlotMuxMxVcTag", "cfgSlotMuxMxVcFunction", "cfgSlotMuxMxVcRowState")),
    "scr": ("cfgSlotScrVc", ("cfgSlotScrVcTag", "cfgSlotScrVcRowState")),
}
TIPO_NOME = {"enc": "Encoder", "dec": "Decoder", "atm": "VC ATM", "ip": "VC IP", "dx": "VC Demux",
             "mx": "VC Mux", "scr": "VC Scrambler", "?": "Canal"}
TIPO_ICONE = {"enc": "camera-video-symbolic", "dec": "video-display-symbolic", "atm": "network-transmit-receive-symbolic",
              "ip": "network-transmit-receive-symbolic", "dx": "network-receive-symbolic",
              "mx": "network-transmit-symbolic", "scr": "network-transmit-receive-symbolic",
              "?": "dialog-question-symbolic"}


def _txt(v):
    if isinstance(v, (bytes, bytearray)):
        return bytes(v).decode("utf-8", "replace").strip("\x00 ")
    return "" if v is None else str(v)


class Ponto:
    """Um encoder, decoder ou VC que pode ser origem e/ou destino."""

    def __init__(self, slot, canal, tipo, tag="", detalhe="", origem=False, destino=False, ativo=True):
        self.slot, self.canal, self.tipo = slot, canal, tipo
        self.tag, self.detalhe = tag, detalhe
        self.origem, self.destino, self.ativo = origem, destino, ativo
        self.modulo = ""

    @property
    def chave(self):
        return f"{self.slot}:{self.canal}"

    @property
    def nome(self):
        return f"Slot {self.slot} · {TIPO_NOME.get(self.tipo, 'Canal')} {self.canal}"

    @property
    def rotulo(self):
        return self.tag or self.detalhe or self.nome


class Conexao:
    def __init__(self, indice, tag, sslot, schan, dslot, dchan, estado, papel):
        self.indice, self.tag = indice, tag
        self.sslot, self.schan, self.dslot, self.dchan = sslot, schan, dslot, dchan
        self.estado, self.papel = estado, papel

    @property
    def origem(self):
        return f"{self.sslot}:{self.schan}"

    @property
    def destino(self):
        return f"{self.dslot}:{self.dchan}"


def _papel_ponto(tipo, cel, mib, nomes):
    """Decide se o ponto pode ser origem e/ou destino."""
    if tipo == "enc":
        return True, False
    if tipo == "dec":
        return False, True
    if tipo == "dx":
        return True, False
    if tipo == "mx":
        return False, True
    if tipo == "ip":
        fn = mib.get(nomes[1]).enums.get(cel.get(nomes[1]), "") if mib.get(nomes[1]) else ""
        if fn.endswith("-rx"):
            return True, False
        if fn.endswith("-tx"):
            return False, True
        return True, True
    if tipo == "atm":
        tx, rx = cel.get("cfgSlotAtmVcTxRate"), cel.get("cfgSlotAtmVcRxRate")
        if tx is None and rx is None:
            return True, True
        return bool(rx), bool(tx)
    return True, True


class Mapa:
    """Fotografia das origens, destinos e conexoes de um NetVX."""

    def __init__(self):
        self.pontos = {}     # chave -> Ponto
        self.conexoes = []   # [Conexao]
        self.modulos = {}    # slot -> nome do modulo
        self.hint = 0
        self.max = 1024

    def ponto(self, chave):
        p = self.pontos.get(chave)
        if p is None:
            s, c = (int(x) for x in chave.split(":"))
            p = Ponto(s, c, "?", detalhe="não encontrado na configuração", origem=True, destino=True)
            p.modulo = self.modulos.get(s, "")
            self.pontos[chave] = p
        return p

    def da_origem(self, chave):
        return [x for x in self.conexoes if x.origem == chave]

    def do_destino(self, chave):
        return [x for x in self.conexoes if x.destino == chave]

    # ------------------------------------------------------------ regras
    def verificar(self, origem, destino):
        """Devolve (erros, avisos) para ligar origem -> destino."""
        erros, avisos = [], []
        o, d = self.pontos.get(origem), self.pontos.get(destino)
        if not o or not d:
            erros.append("Origem ou destino desconhecido.")
            return erros, avisos
        if origem == destino:
            erros.append("Origem e destino são o mesmo ponto.")
        if not o.origem:
            erros.append(f"{o.nome} não pode ser origem.")
        if not d.destino:
            erros.append(f"{d.nome} não pode ser destino.")
        if any(x.destino == destino for x in self.da_origem(origem)):
            erros.append("Já existe uma conexão entre esses dois pontos.")
        if len(self.da_origem(origem)) >= MAX_POR_ORIGEM:
            erros.append(f"A origem já tem {MAX_POR_ORIGEM} conexões (limite do NetVX).")
        if not o.ativo:
            avisos.append(f"{o.nome} está inativo: a conexão não vai transportar sinal até ele ser ativado.")
        if not d.ativo:
            avisos.append(f"{d.nome} está inativo: a conexão não vai transportar sinal até ele ser ativado.")
        return erros, avisos

    def reserva_existente(self, destino):
        return [x for x in self.do_destino(destino) if x.papel in (1, 2) or x.estado == 5]

    def principais(self, destino):
        return [x for x in self.do_destino(destino) if x.papel == 0 and x.estado != 5]


def ler_mapa(cli, mib, ler_tabela):
    """Le tudo o que a tela de conexoes precisa. ler_tabela vem de ui_equipamento."""
    mapa = Mapa()
    g = mib.get
    # modulos por slot
    cols = [g(n) for n in ("statSlotGenTypeName", "statSlotGenType")]
    cols = [c for c in cols if c]
    if cols:
        for suf, cel in ler_tabela(cli, [c.oid for c in cols]).items():
            if not suf:
                continue
            nome = _txt(cel.get(cols[0].oid, (None, b""))[1])
            if not nome and len(cols) > 1 and cols[1].oid in cel:
                nome = cols[1].enums.get(cel[cols[1].oid][1], "")
            mapa.modulos[suf[0]] = nome.upper()
    # pontos
    for tipo, (base, nomes) in FONTES.items():
        nds = [g(n) for n in nomes]
        if not nds or nds[0] is None:
            continue
        nds = [n for n in nds if n and n.readable]
        try:
            linhas = ler_tabela(cli, [n.oid for n in nds])
        except snmp.SnmpError:
            continue
        for suf, celoid in linhas.items():
            if len(suf) < 2:
                continue
            cel = {n.name: celoid.get(n.oid, (None, None))[1] for n in nds}
            tag = _txt(cel.get(nomes[0]))
            detalhe = ""
            if tipo == "enc":
                detalhe = _txt(cel.get("cfgSlotEncPgmName"))
            elif tipo == "dec" and cel.get("cfgSlotDecPgmProgNum"):
                detalhe = f"programa {cel['cfgSlotDecPgmProgNum']}"
            elif len(nomes) > 1 and g(nomes[1]) and g(nomes[1]).enums and cel.get(nomes[1]) is not None:
                detalhe = g(nomes[1]).enums.get(cel[nomes[1]], "")
            ativo = True
            estado_nome = next((n for n in nomes if n.endswith("RowState")), None)
            if estado_nome and cel.get(estado_nome) is not None:
                ativo = cel[estado_nome] in (1, 5)
            ori, dst = _papel_ponto(tipo, cel, mib, nomes)
            p = Ponto(suf[0], suf[1], tipo, tag, detalhe, ori, dst, ativo)
            p.modulo = mapa.modulos.get(suf[0], "")
            mapa.pontos[p.chave] = p
    # conexoes
    nds = [g(n) for n in XC_COLS]
    if all(nds):
        linhas = ler_tabela(cli, [n.oid for n in nds])
        for suf, celoid in linhas.items():
            if not suf:
                continue
            v = {n.name: celoid.get(n.oid, (None, None))[1] for n in nds}
            x = Conexao(suf[0], _txt(v["cfgSysXcTag"]), v["cfgSysXcSSlot"] or 0, v["cfgSysXcSChan"] or 0,
                        v["cfgSysXcDSlot"] or 0, v["cfgSysXcDChan"] or 0,
                        v["cfgSysXcRowState"] if v["cfgSysXcRowState"] is not None else 0,
                        v["cfgSysXcRole"] or 0)
            mapa.conexoes.append(x)
            if x.sslot and x.schan:
                mapa.ponto(x.origem)
            if x.dslot and x.dchan:
                mapa.ponto(x.destino)
    for n, attr in (("cfgSysXcHint", "hint"), ("devGenXcMax", "max")):
        nd = g(n)
        if nd:
            try:
                setattr(mapa, attr, cli.get_one(nd.oid + (0,))[2] or 0)
            except snmp.SnmpError:
                pass
    return mapa


# ------------------------------------------------------------------ operacoes

class Operacao:
    """Uma alteracao pendente de conexao. executar(cli, mib) faz os SETs."""

    def __init__(self, tipo, descricao, **kw):
        self.tipo = tipo            # criar, apagar, renomear, estado
        self.descricao = descricao
        self.kw = kw

    def executar(self, cli, mib):
        g = mib.get
        k = self.kw

        def col(nome, idx):
            return g(nome).oid + (idx,)
        if self.tipo == "apagar":
            cli.set([(col("cfgSysXcRowState", k["indice"]), snmp.INT, 3)])
            return f"conexão {k['indice']} apagada"
        if self.tipo == "renomear":
            cli.set([(col("cfgSysXcTag", k["indice"]), snmp.OCTETS, k["tag"].encode("utf-8"))])
            return f"conexão {k['indice']} renomeada"
        if self.tipo == "estado":
            cli.set([(col("cfgSysXcRowState", k["indice"]), snmp.INT, k["estado"])])
            return f"conexão {k['indice']} {ESTADOS.get(k['estado'], '')}"
        if self.tipo == "criar":
            for idx in k.get("substituir", []):
                cli.set([(col("cfgSysXcRowState", idx), snmp.INT, 3)])
            hint = cli.get_one(g("cfgSysXcHint").oid + (0,))[2]
            if not hint:
                raise snmp.SnmpError("o NetVX não tem índice livre para nova conexão")
            cli.set([(col("cfgSysXcRowState", hint), snmp.INT, 2)])
            try:
                vbs = [(col("cfgSysXcSSlot", hint), snmp.INT, k["sslot"]),
                       (col("cfgSysXcSChan", hint), snmp.INT, k["schan"]),
                       (col("cfgSysXcDSlot", hint), snmp.INT, k["dslot"]),
                       (col("cfgSysXcDChan", hint), snmp.INT, k["dchan"]),
                       (col("cfgSysXcTag", hint), snmp.OCTETS, k["tag"].encode("utf-8")),
                       (col("cfgSysXcRole", hint), snmp.INT, k["papel"])]
                cli.set(vbs)
                cli.set([(col("cfgSysXcRowState", hint), snmp.INT, 5 if k["papel"] in (1, 2) else 1)])
            except snmp.SnmpError:
                try:  # desfaz a linha criada pela metade
                    cli.set([(col("cfgSysXcRowState", hint), snmp.INT, 3)])
                except snmp.SnmpError:
                    pass
                raise
            return f"conexão {hint} criada"
        raise ValueError(self.tipo)


def comando(cli, mib, nome, indice):
    """Failover/failback manual (utilCmdFailoverXc / utilCmdFailbackXc)."""
    cli.set([(mib.get(nome).oid + (0,), snmp.INT, indice)])
