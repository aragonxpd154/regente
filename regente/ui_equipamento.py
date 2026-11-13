# -*- coding: utf-8 -*-
"""Pagina de um equipamento: chassi, alarmes, navegadores da MIB e explorador SNMP."""
import os
import socket
import time

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, GObject, Gtk, Pango  # noqa: E402

from . import snmp  # noqa: E402
from .ui_comum import (led, limpar, no_main, pill_sev, status_page, titulo_campo,  # noqa: E402
                       titulo_grupo, toolbar, uptime_txt)
from .ui_paginas import LED_ROTULOS, linha_evento  # noqa: E402
from .ui_conexoes import AbaConexoes, executar_operacoes  # noqa: E402

STATUS_SLOT = {0: ("Desligado", "dim-label"), 1: ("Inicializando", "warning"), 2: ("Falha", "error"),
               3: ("Em serviço", "success"), 4: ("Tipo errado", "error"), 5: ("Vazio", "dim-label"),
               6: ("—", "dim-label")}
TAG_POR_BASE = {"int": snmp.INT, "uint": snmp.GAUGE32, "timeticks": snmp.TIMETICKS, "ip": snmp.IPADDR,
                "oid": snmp.OID, "string": snmp.OCTETS, "octets": snmp.OCTETS, "mac": snmp.OCTETS,
                "bits": snmp.OCTETS, "counter": snmp.COUNTER32, "counter64": snmp.COUNTER64}


# ------------------------------------------------------------------ leitura de tabelas

def ler_tabela(cli, colunas, limite=2000, cancel=None):
    """Le varias colunas por linha (um GETNEXT com todas as colunas). Devolve
    {sufixo_indice: {coluna_oid: (tag, valor)}} em ordem."""
    linhas = {}
    for i in range(0, len(colunas), 16):
        lote = [tuple(c) for c in colunas[i:i + 16]]
        cur = list(lote)
        vivos = list(range(len(lote)))
        n = 0
        while vivos and n < limite:
            if cancel and cancel.is_set():
                return linhas
            try:
                vbs = cli.getnext([cur[k] for k in vivos])
            except snmp.SnmpPduError as e:
                if e.status == 2 and len(vivos) > 1:  # v1: alguma coluna chegou ao fim da MIB
                    k = vivos[max(0, e.index - 1)] if e.index else vivos[-1]
                    vivos.remove(k)
                    continue
                if e.status == 2:
                    break
                raise
            novos = []
            for k, (o, t, v) in zip(vivos, vbs):
                col = lote[k]
                if t == snmp.ENDOFMIB or o[:len(col)] != col or o <= cur[k]:
                    continue
                linhas.setdefault(o[len(col):], {})[col] = (t, v)
                cur[k] = o
                novos.append(k)
            vivos = novos
            n += 1
    return dict(sorted(linhas.items()))


def decodificar_indice(mib, row, suf):
    cols = mib.index_columns(row)
    out, i = [], 0
    for c in cols:
        if i >= len(suf):
            break
        if c.base == "ip":
            out.append(".".join(map(str, suf[i:i + 4])))
            i += 4
        elif c.base in ("string", "octets", "mac"):
            fixo = c.size[0][0] if c.size and c.size[0][0] == c.size[0][1] else None
            n = fixo if fixo else suf[i]
            ini = i if fixo else i + 1
            bs = bytes(x & 0xFF for x in suf[ini:ini + n])
            out.append(bs.decode("latin-1") if all(32 <= b < 127 for b in bs) else bs.hex(":"))
            i = ini + n
        else:
            v = suf[i]
            out.append(c.enums.get(v, str(v)) if c.enums else str(v))
            i += 1
    if i < len(suf):
        out.append(".".join(map(str, suf[i:])))
    return out


# ------------------------------------------------------------------ modelo para ColumnView

class Linha(GObject.Object):
    def __init__(self, valores, sufixo, crus):
        super().__init__()
        self.valores = valores
        self.sufixo = sufixo
        self.crus = crus


def tabela_view(cabecalhos, linhas, ao_ativar=None):
    store = Gio.ListStore(item_type=Linha)
    for ln in linhas:
        store.append(ln)
    sel = Gtk.SingleSelection(model=store)
    cv = Gtk.ColumnView(model=sel, show_row_separators=True, show_column_separators=True, reorderable=False)
    cv.add_css_class("data-table")
    for i, cab in enumerate(cabecalhos):
        fac = Gtk.SignalListItemFactory()

        def setup(_f, item):
            lb = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END)
            item.set_child(lb)

        def bind(_f, item, i=i):
            ln = item.get_item()
            v = ln.valores[i] if i < len(ln.valores) else ""
            lb = item.get_child()
            lb.set_text(v)
            lb.set_tooltip_text(v if len(v) > 30 else None)
        fac.connect("setup", setup)
        fac.connect("bind", bind)
        col = Gtk.ColumnViewColumn(title=cab, factory=fac, resizable=True)
        maior = max([len(cab)] + [len(ln.valores[i]) for ln in linhas[:200] if i < len(ln.valores)])
        col.set_fixed_width(max(60, min(300, 8 * maior + 24)))
        cv.append_column(col)
    if ao_ativar:
        cv.connect("activate", lambda _cv, pos: ao_ativar(store.get_item(pos)))
    sc = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.AUTOMATIC, vscrollbar_policy=Gtk.PolicyType.NEVER,
                            propagate_natural_height=True)
    sc.set_child(cv)
    sc.add_css_class("card")
    return sc


# ------------------------------------------------------------------ editor de valores

def _texto_editavel(mib, nd, tag, val):
    if val is None:
        return ""
    if tag == snmp.IPADDR and isinstance(val, (bytes, bytearray)):
        return socket.inet_ntoa(bytes(val))
    if tag == snmp.OID:
        return ".".join(map(str, val))
    if isinstance(val, (bytes, bytearray)):
        try:
            s = bytes(val).decode("utf-8")
            if all(c.isprintable() for c in s):
                return s
        except UnicodeDecodeError:
            pass
        return bytes(val).hex(" ")
    return str(val)


def _converter(nd, tag, texto, original):
    """Texto -> (tag, valor) validado conforme a MIB. Levanta ValueError com mensagem."""
    tag = tag or TAG_POR_BASE.get(nd.base, snmp.OCTETS)
    if tag in (snmp.INT, snmp.GAUGE32, snmp.COUNTER32, snmp.TIMETICKS, snmp.UINT32):
        try:
            v = int(texto.strip())
        except ValueError:
            raise ValueError("digite um número inteiro")
        if nd.range and not any(lo <= v <= hi for lo, hi in nd.range):
            raise ValueError("fora da faixa " + ", ".join(f"{lo}…{hi}" for lo, hi in nd.range))
        return tag, v
    if tag == snmp.IPADDR:
        try:
            return tag, socket.inet_aton(texto.strip())
        except OSError:
            raise ValueError("endereço IP inválido")
    if tag == snmp.OID:
        try:
            return tag, tuple(int(x) for x in texto.strip().strip(".").split("."))
        except ValueError:
            raise ValueError("OID inválido")
    # octetos: se o original nao era texto, aceita hexa
    hexa = isinstance(original, (bytes, bytearray)) and original and not _texto_imprimivel(original)
    if hexa:
        try:
            b = bytes.fromhex(texto.replace(":", " "))
        except ValueError:
            raise ValueError("digite bytes em hexadecimal (ex.: 00 0C 4A)")
    else:
        b = texto.encode("utf-8")
    if nd.size and not any(lo <= len(b) <= hi for lo, hi in nd.size):
        raise ValueError("tamanho deve ser " + ", ".join(f"{lo}…{hi}" for lo, hi in nd.size) + " caracteres")
    return tag, b


def _texto_imprimivel(b):
    try:
        return all(c.isprintable() for c in bytes(b).decode("utf-8"))
    except UnicodeDecodeError:
        return False


class EditorValores(Adw.Dialog):
    """Edita um ou mais campos. campos: lista de (rotulo, node, oid, (tag, valor_atual))."""

    def __init__(self, titulo, campos, ao_confirmar):
        super().__init__(title=titulo, content_width=520)
        self.campos = campos
        self.ao_confirmar = ao_confirmar
        self.widgets = []
        tv, hb = toolbar()
        hb.set_show_end_title_buttons(False)
        hb.set_show_start_title_buttons(False)
        cancelar = Gtk.Button(label="Cancelar")
        cancelar.connect("clicked", lambda *_: self.close())
        hb.pack_start(cancelar)
        ok = Gtk.Button(label="Adicionar às alterações")
        ok.add_css_class("suggested-action")
        ok.connect("clicked", self._ok)
        hb.pack_end(ok)
        page = Adw.PreferencesPage()
        grp = Adw.PreferencesGroup(description="As alterações ficam pendentes até você clicar em "
                                               "“Gravar no equipamento”.")
        page.add(grp)
        for rot, nd, oid, (tag, val) in campos:
            sub = nd.short_desc()
            if nd.enums:
                chaves = sorted(nd.enums)
                row = Adw.ComboRow(title=rot, subtitle=sub,
                                   model=Gtk.StringList.new([f"{nd.enums[k]} ({k})" for k in chaves]))
                if val in chaves:
                    row.set_selected(chaves.index(val))
                self.widgets.append(("enum", row, chaves))
            elif nd.base in ("int", "uint") and nd.range and len(nd.range) == 1 and \
                    nd.range[0][1] - nd.range[0][0] < 10_000_000:
                lo, hi = nd.range[0]
                adj = Gtk.Adjustment(lower=lo, upper=hi, step_increment=1, page_increment=10,
                                     value=val if isinstance(val, int) else lo)
                row = Adw.SpinRow(title=rot, subtitle=f"{sub}  (faixa {lo}…{hi})", adjustment=adj, digits=0)
                self.widgets.append(("spin", row, None))
            else:
                row = Adw.EntryRow(title=rot)
                row.set_text(_texto_editavel(None, nd, tag, val))
                row.set_tooltip_text(" ".join(nd.description.split()))
                self.widgets.append(("texto", row, None))
            grp.add(row)
        self.erro = Gtk.Label(wrap=True, xalign=0, margin_start=12, margin_end=12, margin_bottom=12)
        self.erro.add_css_class("error")
        caixa = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        caixa.append(page)
        caixa.append(self.erro)
        page.set_vexpand(True)
        tv.set_content(caixa)
        self.set_child(tv)
        self.set_content_height(min(640, 160 + 74 * len(campos)))

    def _ok(self, *_):
        mud = []
        for (rot, nd, oid, (tag, val)), (tipo, w, extra) in zip(self.campos, self.widgets):
            try:
                if tipo == "enum":
                    novo = (tag or snmp.INT, extra[w.get_selected()])
                elif tipo == "spin":
                    novo = (tag or TAG_POR_BASE.get(nd.base, snmp.INT), int(w.get_value()))
                else:
                    novo = _converter(nd, tag, w.get_text(), val)
            except ValueError as e:
                self.erro.set_text(f"{rot}: {e}")
                return
            if novo[1] != val:
                mud.append((rot, nd, oid, (tag, val), novo))
        self.close()
        if mud:
            self.ao_confirmar(mud)


# ------------------------------------------------------------------ navegador da MIB

class NavegadorMib(Gtk.Paned):
    def __init__(self, pagina, raiz, editavel):
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, position=300, shrink_start_child=False)
        self.pagina = pagina
        self.nucleo = pagina.nucleo
        self.mib = self.nucleo.mib
        self.editavel = editavel
        self.grupo = None
        self.valores = {}
        esq = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.filtro = Gtk.SearchEntry(placeholder_text="Buscar grupo ou parâmetro", margin_start=8,
                                      margin_end=8, margin_top=8, margin_bottom=4)
        self.filtro.connect("search-changed", lambda *_: self._listar())
        esq.append(self.filtro)
        self.lista = Gtk.ListBox()
        self.lista.add_css_class("navigation-sidebar")
        self.lista.connect("row-selected", self._sel)
        sc = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        sc.set_child(self.lista)
        esq.append(sc)
        self.set_start_child(esq)
        self.stack = Gtk.Stack()
        self.stack.add_named(status_page("view-list-symbolic", "Escolha um grupo",
                                         "Os parâmetros são lidos do equipamento na hora."), "vazio")
        sp = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.CENTER, spacing=12)
        spin = Adw.Spinner() if hasattr(Adw, "Spinner") else Gtk.Spinner(spinning=True)
        spin.set_size_request(32, 32)
        sp.append(spin)
        self.lendo = Gtk.Label(label="Lendo do equipamento…")
        sp.append(self.lendo)
        self.stack.add_named(sp, "lendo")
        self.conteudo = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18, margin_top=18, margin_bottom=18,
                                margin_start=18, margin_end=18)
        sc2 = Gtk.ScrolledWindow(vexpand=True, hexpand=True)
        sc2.set_child(self.conteudo)
        self.stack.add_named(sc2, "conteudo")
        self.set_end_child(self.stack)
        self.grupos = self._grupos(raiz)
        self._listar()

    def _grupos(self, raiz):
        mib = self.mib
        out = []
        r = mib.get(raiz)
        if not r:
            return out

        def tem_dados(nd):
            return any(mib.nodes[c].kind in ("scalar", "table") for c in nd.children)
        fila = [mib.nodes[c] for c in r.children]
        for nd in fila:
            if nd.kind == "node" and tem_dados(nd):
                out.append(nd)
        return out

    def _listar(self):
        limpar(self.lista)
        f = self.filtro.get_text().strip().lower()
        for nd in self.grupos:
            titulo = titulo_grupo(nd.name)
            if f:
                campos = " ".join(self._nomes_campos(nd)).lower()
                if f not in titulo.lower() and f not in nd.name.lower() and f not in campos:
                    continue
            row = Gtk.ListBoxRow()
            row.grupo = nd
            b = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, margin_top=2, margin_bottom=2)
            lb = Gtk.Label(label=titulo, xalign=0, ellipsize=Pango.EllipsizeMode.END)
            b.append(lb)
            n = self._contar(nd)
            s = Gtk.Label(label=n, xalign=0)
            s.add_css_class("caption")
            s.add_css_class("dim-label")
            b.append(s)
            row.set_child(b)
            self.lista.append(row)

    def _nomes_campos(self, nd):
        out = []
        for c in nd.children:
            x = self.mib.nodes[c]
            if x.kind == "scalar":
                out.append(x.name)
            elif x.kind == "table" and x.children:
                out += self.mib.nodes[x.children[0]].children
        return out

    def _contar(self, nd):
        esc = sum(1 for c in nd.children if self.mib.nodes[c].kind == "scalar")
        tab = sum(1 for c in nd.children if self.mib.nodes[c].kind == "table")
        partes = []
        if esc:
            partes.append(f"{esc} parâmetro" + ("s" if esc > 1 else ""))
        if tab:
            partes.append(f"{tab} tabela" + ("s" if tab > 1 else ""))
        return " · ".join(partes)

    def _sel(self, _lb, row):
        if row is None:
            return
        self.grupo = row.grupo
        self.recarregar()

    def recarregar(self):
        if not self.grupo:
            return
        nd = self.grupo
        self.stack.set_visible_child_name("lendo")
        self.lendo.set_text(f"Lendo {titulo_grupo(nd.name)} de {self.pagina.eq.nome}…")
        eq = self.pagina.eq

        def trabalho():
            cli = eq.cliente()
            try:
                escalares = [self.mib.nodes[c] for c in nd.children
                             if self.mib.nodes[c].kind == "scalar" and self.mib.nodes[c].readable]
                vals = {}
                for i in range(0, len(escalares), 12):
                    lote = escalares[i:i + 12]
                    try:
                        for (o, t, v) in cli.get([x.oid + (0,) for x in lote]):
                            vals[o] = (t, v)
                    except snmp.SnmpPduError:
                        for x in lote:  # v1: um objeto inexistente derruba o lote; le um a um
                            try:
                                o, t, v = cli.get_one(x.oid + (0,))
                                vals[o] = (t, v)
                            except snmp.SnmpPduError:
                                pass
                tabelas = []
                for c in nd.children:
                    tb = self.mib.nodes[c]
                    if tb.kind != "table" or not tb.children:
                        continue
                    row, cols = self.mib.columns(tb.name)
                    leg = [x for x in cols if x.readable]
                    linhas = ler_tabela(cli, [x.oid for x in leg]) if leg else {}
                    tabelas.append((tb, row, leg, linhas))
                return escalares, vals, tabelas
            finally:
                cli.close()

        def pronto(res, err):
            no_main(self._mostrar, nd, res, err)
        self.nucleo.em_thread(trabalho, pronto)

    def _mostrar(self, nd, res, err):
        if nd is not self.grupo:
            return
        limpar(self.conteudo)
        if err:
            self.conteudo.append(status_page("network-offline-symbolic", "Não foi possível ler", str(err)))
            self.stack.set_visible_child_name("conteudo")
            return
        escalares, vals, tabelas = res
        cab = Gtk.Box(spacing=12)
        t = Gtk.Label(label=titulo_grupo(nd.name), xalign=0, hexpand=True)
        t.add_css_class("title-2")
        cab.append(t)
        rb = Gtk.Button(icon_name="view-refresh-symbolic", tooltip_text="Ler novamente")
        rb.connect("clicked", lambda *_: self.recarregar())
        cab.append(rb)
        self.conteudo.append(cab)
        pend = self.pagina.pendentes
        if escalares:
            g = Adw.PreferencesGroup(title="Parâmetros")
            for x in escalares:
                oid = x.oid + (0,)
                tag, val = vals.get(oid, (None, None))
                txt = self.mib.format_value(x, tag, val) if tag is not None else "(não disponível)"
                row = Adw.ActionRow(title=titulo_campo(x.name, nd.name), subtitle=x.short_desc())
                row.set_subtitle_lines(2)
                row.set_tooltip_text(f"{x.name}  ({x.oid_str}.0)\n\n" + " ".join(x.description.split()))
                lb = Gtk.Label(label=txt, xalign=1, wrap=True, max_width_chars=36, selectable=True)
                if oid in pend:
                    lb.set_label(f"{txt}  →  {self.mib.format_value(x, *pend[oid][4])}")
                    lb.add_css_class("valor-alterado")
                row.add_suffix(lb)
                if self.editavel and x.writable and tag is not None:
                    b = Gtk.Button(icon_name="document-edit-symbolic", valign=Gtk.Align.CENTER,
                                   tooltip_text="Editar", sensitive=self.pagina.modo_edicao)
                    b.add_css_class("flat")
                    b.connect("clicked", lambda _b, x=x, oid=oid, tv=(tag, val): self._editar(
                        titulo_campo(x.name, nd.name), [(titulo_campo(x.name, nd.name), x, oid, tv)]))
                    row.add_suffix(b)
                g.add(row)
            self.conteudo.append(g)
        for tb, row, cols, linhas in tabelas:
            g = Adw.PreferencesGroup(title=titulo_grupo(tb.name.replace("Table", "")),
                                     description=tb.short_desc())
            if tb.name == "cfgSysXcTable":
                g.set_description("Para criar, apagar, trocar origem/destino ou fazer failover, use a aba "
                                  "Conexões (arrastar e soltar). Aqui dá para conferir e renomear.")
            idx = self.mib.index_columns(row)
            cabs = [titulo_campo(c.name, row.name.replace("Entry", "")) for c in idx] + \
                   [titulo_campo(c.name, row.name.replace("Entry", "")) for c in cols]
            itens = []
            for suf, cel in linhas.items():
                vs = decodificar_indice(self.mib, row, suf)
                vs += [""] * (len(idx) - len(vs))
                for c in cols:
                    o = c.oid + suf
                    tv = cel.get(c.oid)
                    s = self.mib.format_value(c, *tv) if tv else ""
                    if o in pend:
                        s = f"{s} → {self.mib.format_value(c, *pend[o][4])}"
                    vs.append(s)
                itens.append(Linha(vs, suf, cel))
            if itens:
                editaveis = [c for c in cols if c.writable] if self.editavel else []
                ativar = (lambda ln, cols=cols, row=row: self._editar_linha(row, cols, ln)) if editaveis else None
                g.add(tabela_view(cabs, itens, ativar))
                if editaveis:
                    dica = Gtk.Label(label="Clique duas vezes numa linha para editar (com o modo edição ligado).",
                                     xalign=0)
                    dica.add_css_class("caption")
                    dica.add_css_class("dim-label")
                    g.add(dica)
            else:
                vz = Gtk.Label(label="Tabela vazia neste equipamento.", xalign=0)
                vz.add_css_class("dim-label")
                g.add(vz)
            self.conteudo.append(g)
        if not escalares and not tabelas:
            self.conteudo.append(status_page("dialog-information-symbolic", "Grupo sem dados legíveis"))
        self.stack.set_visible_child_name("conteudo")

    def _editar(self, titulo, campos):
        if not self.pagina.modo_edicao:
            self.pagina.janela.toast("Ligue o modo edição para alterar parâmetros")
            return
        EditorValores(titulo, campos, self.pagina.adicionar_pendentes).present(self.pagina.janela)

    def _editar_linha(self, row, cols, ln):
        base = row.name.replace("Entry", "")
        campos = []
        for c in cols:
            if not c.writable or c.oid not in ln.crus:
                continue
            campos.append((titulo_campo(c.name, base), c, c.oid + ln.sufixo, ln.crus[c.oid]))
        if campos:
            idx = " / ".join(decodificar_indice(self.mib, row, ln.sufixo))
            self._editar(f"{titulo_grupo(base)} — {idx}", campos)


# ------------------------------------------------------------------ chassi

class AbaChassi(Gtk.Box):
    def __init__(self, pagina):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.pagina = pagina
        self.nucleo = pagina.nucleo
        self.mib = self.nucleo.mib
        sc = Gtk.ScrolledWindow(vexpand=True)
        self.caixa = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18, margin_top=18, margin_bottom=18,
                             margin_start=18, margin_end=18)
        clamp = Adw.Clamp(maximum_size=1400)
        clamp.set_child(self.caixa)
        sc.set_child(clamp)
        self.append(sc)
        self.recarregar()

    def recarregar(self):
        eq = self.pagina.eq
        nomes = ("statSlotGenType", "statSlotGenStatus", "statSlotGenTypeName", "statSlotGenFault",
                 "statSlotGenLed1", "statSlotGenLed2", "statSlotGenLed3", "statSlotGenLed4", "statSlotGenLed5",
                 "statSlotGenSerNum", "statSlotGenVersion")
        cols = [self.mib.get(n) for n in nomes]
        cols = [c for c in cols if c]

        def trabalho():
            cli = eq.cliente()
            try:
                return ler_tabela(cli, [c.oid for c in cols]) if cols else {}
            finally:
                cli.close()
        self.nucleo.em_thread(trabalho, lambda r, e: no_main(self._mostrar, r, e, cols))

    def _mostrar(self, linhas, err, cols):
        limpar(self.caixa)
        eq = self.pagina.eq
        st = self.nucleo.estados.get(eq.id)
        # faixa do chassi
        ch = Gtk.Box(spacing=24)
        ch.add_css_class("chassi")
        esq = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, hexpand=True)
        nm = Gtk.Label(label=(st.info.get("statSysGenChassisName") if st and st.info.get("statSysGenChassisName")
                              else eq.nome), xalign=0)
        nm.add_css_class("title-2")
        esq.append(nm)
        partes = [os.path.basename(eq.local) if eq.backup else eq.ip]
        if st and st.info.get("statSysGenFwTitle"):
            partes.append(st.info["statSysGenFwTitle"])
        if st and st.info.get("statSysGenVersion"):
            partes.append("firmware " + st.info["statSysGenVersion"])
        if st and st.info.get("statSysGenSerNum"):
            partes.append("S/N " + st.info["statSysGenSerNum"])
        d = Gtk.Label(label="  ·  ".join(partes), xalign=0, wrap=True)
        d.add_css_class("dim-label")
        esq.append(d)
        if eq.backup:
            texto = f"Backup salvo em {eq.backup.data_br}"
        elif st and st.online:
            texto = f"No ar há {uptime_txt(st.uptime)}"
        else:
            texto = st.erro if st else "Consultando…"
        u = Gtk.Label(label=texto, xalign=0)
        u.add_css_class("dim-label")
        esq.append(u)
        ch.append(esq)
        if st and st.leds:
            lg = Gtk.Grid(column_spacing=8, row_spacing=6, valign=Gtk.Align.CENTER)
            for i, (n, rot) in enumerate(LED_ROTULOS):
                if n in st.leds:
                    lg.attach(led(st.leds[n]), 0, i, 1, 1)
                    lb = Gtk.Label(label=rot, xalign=0)
                    lg.attach(lb, 1, i, 1, 1)
            ch.append(lg)
        self.caixa.append(ch)
        if err:
            self.caixa.append(status_page("network-offline-symbolic", "Não foi possível ler o chassi", str(err)))
            return
        if not linhas:
            self.caixa.append(status_page("dialog-information-symbolic", "Sem informação de slots",
                                          "O equipamento não respondeu à tabela statSlotGen."))
            return
        titulo = Gtk.Label(label="Módulos", xalign=0)
        titulo.add_css_class("title-3")
        self.caixa.append(titulo)
        flow = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, min_children_per_line=2,
                           max_children_per_line=8, column_spacing=10, row_spacing=10, homogeneous=True)
        porcol = {c.name: c for c in cols}
        slots = {s[0]: cel for s, cel in linhas.items() if s}
        maxslot = max(17, max(slots) if slots else 0)
        for slot in range(1, maxslot + 1):
            cel = slots.get(slot, {})

            def v(nome):
                c = porcol.get(nome)
                return cel.get(c.oid, (None, None))[1] if c else None
            card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            card.add_css_class("card")
            card.add_css_class("slot-card")
            status = v("statSlotGenStatus")
            presente = cel and status not in (5, 6, None)
            if eq.backup:  # o EM grava Status=none; vale o tipo do modulo
                status = None
                presente = bool(cel) and v("statSlotGenType") not in (0, None)
            if not presente:
                card.add_css_class("vazio")
            if status in (2, 4):
                card.add_css_class("fault")
            top = Gtk.Box(spacing=8)
            n = Gtk.Label(label=str(slot), xalign=0)
            n.add_css_class("slot-num")
            top.append(n)
            leds = Gtk.Box(spacing=4, hexpand=True, halign=Gtk.Align.END)
            for k in range(1, 6):
                lv = v(f"statSlotGenLed{k}")
                if lv is not None:
                    leds.append(led(lv))
            top.append(leds)
            card.append(top)
            tipo = v("statSlotGenTypeName")
            tipo = tipo.decode("latin-1", "replace") if isinstance(tipo, bytes) else ""
            if not tipo and porcol.get("statSlotGenType") and v("statSlotGenType") is not None:
                tipo = porcol["statSlotGenType"].enums.get(v("statSlotGenType"), "")
            tl = Gtk.Label(label=tipo.upper() if presente else "vazio", xalign=0)
            tl.add_css_class("heading")
            card.append(tl)
            txt, css = STATUS_SLOT.get(status, ("—", "dim-label"))
            if eq.backup and presente:
                txt, css = "registrado no backup", "dim-label"
            sl = Gtk.Label(label=txt, xalign=0)
            sl.add_css_class(css)
            sl.add_css_class("caption")
            card.append(sl)
            falha = v("statSlotGenFault")
            if isinstance(falha, bytes) and falha.strip():
                fl = Gtk.Label(label=falha.decode("latin-1"), xalign=0, wrap=True)
                fl.add_css_class("error")
                fl.add_css_class("caption")
                card.append(fl)
            ser, ver = v("statSlotGenSerNum"), v("statSlotGenVersion")
            if presente and (ser or ver):
                info = "  ·  ".join(x.decode("latin-1") for x in (ser, ver) if isinstance(x, bytes) and x)
                il = Gtk.Label(label=info, xalign=0, ellipsize=Pango.EllipsizeMode.END)
                il.add_css_class("caption")
                il.add_css_class("dim-label")
                card.append(il)
            flow.append(card)
        self.caixa.append(flow)


# ------------------------------------------------------------------ alarmes do equipamento

class AbaAlarmes(Gtk.Box):
    def __init__(self, pagina):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.pagina = pagina
        self.nucleo = pagina.nucleo
        self.mib = self.nucleo.mib
        sc = Gtk.ScrolledWindow(vexpand=True)
        self.caixa = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18, margin_top=18, margin_bottom=18,
                             margin_start=18, margin_end=18)
        clamp = Adw.Clamp(maximum_size=1300)
        clamp.set_child(self.caixa)
        sc.set_child(clamp)
        self.append(sc)
        self.recarregar()

    def recarregar(self):
        eq = self.pagina.eq
        row = self.mib.get("almCurEntry")
        cols = [self.mib.get(n) for n in ("almCurDesc", "almCurTag")] if row else []
        cols = [c for c in cols if c and c.readable]

        def trabalho():
            if not cols:
                return {}
            cli = eq.cliente()
            try:
                return ler_tabela(cli, [c.oid for c in cols])
            finally:
                cli.close()
        self.nucleo.em_thread(trabalho, lambda r, e: no_main(self._mostrar, r, e, row, cols))

    def _mostrar(self, linhas, err, row, cols):
        limpar(self.caixa)
        eq = self.pagina.eq
        g = Adw.PreferencesGroup(title="Alarmes ativos no equipamento",
                                 description="Lidos agora da tabela almCur do NetVX.")
        if err:
            g.add(Adw.ActionRow(title="Não foi possível ler", subtitle=str(err)))
        elif row is None or self.pagina.eq.tipo != "vr":
            g.add(Adw.ActionRow(title="Indisponível para este tipo de equipamento"))
        elif not linhas:
            r = Adw.ActionRow(title="Nenhum alarme ativo", subtitle="O equipamento não reporta alarmes no momento.")
            r.add_prefix(Gtk.Image(icon_name="emblem-ok-symbolic"))
            g.add(r)
        else:
            tipo_nd = self.mib.get("almCurType")
            for suf, cel in linhas.items():
                idx = decodificar_indice(self.mib, row, suf)
                desc = cel.get(cols[0].oid, (None, b""))[1] or b""
                tag = cel.get(cols[1].oid, (None, b""))[1] if len(cols) > 1 else b""
                tipo_v = suf[3] if len(suf) > 3 else None
                tipo = tipo_nd.enums.get(tipo_v, "") if tipo_nd and tipo_v is not None else ""
                sev = 3 if tipo.endswith("Flt") else 2
                r = Adw.ActionRow(title=desc.decode("utf-8", "replace") or tipo,
                                  subtitle=f"{tipo}  ·  slot {idx[0] if idx else '?'}"
                                           + (f" / {idx[1]}" if len(idx) > 1 else "")
                                           + (f"  ·  {tag.decode('utf-8', 'replace')}" if tag else ""))
                r.add_suffix(pill_sev(sev))
                g.add(r)
        self.caixa.append(g)
        g2 = Adw.PreferencesGroup(title="Alarmes recebidos por trap", description="Ainda não normalizados.")
        lista = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        lista.add_css_class("boxed-list")
        evs = self.nucleo.eventos.ativos(eq.ip)
        for ev in evs:
            lista.append(linha_evento(ev, self.nucleo, self.pagina.janela, self._reconhecer))
        if evs:
            g2.add(lista)
        else:
            g2.add(Adw.ActionRow(title="Nenhum"))
        self.caixa.append(g2)

    def _reconhecer(self, ids):
        self.nucleo.eventos.reconhecer(ids, self.nucleo.usuario)
        self.pagina.janela.eventos_mudaram()


# ------------------------------------------------------------------ explorador

class AbaExplorador(Gtk.Box):
    def __init__(self, pagina):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_top=12, margin_start=12,
                         margin_end=12, margin_bottom=12)
        self.pagina = pagina
        self.nucleo = pagina.nucleo
        self.mib = self.nucleo.mib
        self.cancel = None
        self.resultado = []
        barra = Gtk.Box(spacing=8)
        self.entrada = Gtk.Entry(hexpand=True, placeholder_text="OID ou nome da MIB (ex.: statSysGen, 1.3.6.1.2.1.1)")
        self.entrada.set_text("1.3.6.1.4.1.11268" if pagina.eq.tipo == "vr" else "1.3.6.1.2.1.1")
        self.entrada.connect("activate", lambda *_: self._walk())
        barra.append(self.entrada)
        self.bwalk = Gtk.Button(label="Percorrer")
        self.bwalk.add_css_class("suggested-action")
        self.bwalk.connect("clicked", lambda *_: self._walk())
        barra.append(self.bwalk)
        self.bparar = Gtk.Button(label="Parar", sensitive=False)
        self.bparar.connect("clicked", lambda *_: self.cancel and self.cancel.set())
        barra.append(self.bparar)
        bexp = Gtk.Button(icon_name="document-save-symbolic", tooltip_text="Salvar resultado (texto)")
        bexp.connect("clicked", self._salvar)
        barra.append(bexp)
        self.append(barra)
        self.info = Gtk.Label(xalign=0, label="Somente leitura (GETNEXT). Útil para conferir valores e "
                                               "levantar a configuração de um equipamento.")
        self.info.add_css_class("dim-label")
        self.append(self.info)
        self.texto = Gtk.TextView(editable=False, monospace=True, wrap_mode=Gtk.WrapMode.NONE)
        sc = Gtk.ScrolledWindow(vexpand=True)
        sc.set_child(self.texto)
        sc.add_css_class("card")
        self.append(sc)

    def _oid(self, s):
        s = s.strip()
        if not s:
            return None
        if s[0].isdigit() or s[0] == ".":
            return tuple(int(x) for x in s.strip(".").split("."))
        nd = self.mib.get(s.split(".")[0])
        if not nd or not nd.oid:
            return None
        resto = s.split(".")[1:]
        return nd.oid + tuple(int(x) for x in resto)

    def _walk(self):
        try:
            raiz = self._oid(self.entrada.get_text())
        except ValueError:
            raiz = None
        if not raiz:
            self.info.set_text("OID ou nome não reconhecido.")
            return
        import threading
        self.cancel = threading.Event()
        self.bwalk.set_sensitive(False)
        self.bparar.set_sensitive(True)
        self.texto.get_buffer().set_text("")
        self.resultado = []
        eq = self.pagina.eq
        t0 = time.time()

        def trabalho():
            cli = eq.cliente()
            n = 0
            lote = []
            try:
                for o, t, v in cli.walk(raiz, cancel=self.cancel):
                    nd, _ = self.mib.lookup(o)
                    linha = f"{self.mib.oid_name(o)} = {self.mib.format_value(nd, t, v)}"
                    lote.append(linha)
                    n += 1
                    if len(lote) >= 200:
                        no_main(self._acrescentar, lote, n)
                        lote = []
                return n
            finally:
                if lote:
                    no_main(self._acrescentar, lote, n)
                cli.close()

        def pronto(n, err):
            no_main(self._fim, n, err, time.time() - t0)
        self.nucleo.em_thread(trabalho, pronto)

    def _acrescentar(self, linhas, n):
        self.resultado += linhas
        buf = self.texto.get_buffer()
        buf.insert(buf.get_end_iter(), "\n".join(linhas) + "\n")
        self.info.set_text(f"{n} objetos lidos…")

    def _fim(self, n, err, dt):
        self.bwalk.set_sensitive(True)
        self.bparar.set_sensitive(False)
        if err:
            self.info.set_text(f"Parou com erro: {err}")
        else:
            self.info.set_text(f"{n or 0} objetos em {dt:.1f} s.")

    def _salvar(self, *_):
        dlg = Gtk.FileDialog(initial_name=f"{self.pagina.eq.nome}-snmp-{time.strftime('%Y%m%d-%H%M')}.txt")

        def feito(d, res):
            try:
                f = d.save_finish(res)
            except GLib.Error:
                return
            with open(f.get_path(), "w", encoding="utf-8") as fh:
                fh.write("\n".join(self.resultado) + "\n")
            self.pagina.janela.toast("Resultado salvo")
        dlg.save(self.pagina.janela, None, feito)


# ------------------------------------------------------------------ pagina do equipamento

class PaginaEquipamento(Gtk.Box):
    def __init__(self, janela, eq):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.janela = janela
        self.nucleo = janela.nucleo
        self.eq = eq
        self.modo_edicao = False
        self.pendentes = {}  # oid -> (rotulo, node, oid, antigo, novo)
        self.ops = []        # operacoes de cross-conexao pendentes
        self.conexoes = None
        self.titulo = Adw.WindowTitle(title=eq.nome, subtitle=f"{eq.ip} · {eq.tipo_nome}")
        hb = Adw.HeaderBar()
        hb.set_title_widget(self.titulo)
        self.stack = Adw.ViewStack()
        tv, _ = toolbar(header=hb)
        rb = Gtk.Button(icon_name="view-refresh-symbolic", tooltip_text="Ler novamente")
        rb.connect("clicked", lambda *_: self.recarregar())
        hb.pack_end(rb)
        b = eq.backup
        acoes = Gio.SimpleActionGroup()
        for nome, cb in (("salvar-vr", lambda *_: ui_backup.salvar_vr(self)),
                         ("comparar", lambda *_: ui_backup.escolher_alvo(self)),
                         ("fechar-backup", lambda *_: self.janela.fechar_backup(self.eq))):
            a = Gio.SimpleAction.new(nome, None)
            a.connect("activate", cb)
            acoes.add_action(a)
        self.insert_action_group("pg", acoes)
        menu = Gio.Menu()
        if b:
            menu.append("Comparar com equipamento…", "pg.comparar")
            menu.append("Fechar backup", "pg.fechar-backup")
            self.titulo.set_subtitle(f"Backup .vr · {b.data_br} · firmware {b.firmware or '?'}")
        else:
            menu.append("Salvar backup (.vr)…", "pg.salvar-vr")
            menu.append("Editar cadastro", "win.editar-eq")
            menu.append("Remover equipamento", "win.remover-eq")
        mb = Gtk.MenuButton(icon_name="view-more-symbolic", menu_model=menu)
        hb.pack_end(mb)
        self.sw_edicao = Gtk.Switch(valign=Gtk.Align.CENTER, tooltip_text="Permite alterar parâmetros do equipamento")
        self.sw_edicao.connect("notify::active", self._modo)
        eb = Gtk.Box(spacing=6)
        eb.append(Gtk.Label(label="Modo edição"))
        eb.append(self.sw_edicao)
        hb.pack_start(eb)
        eb.set_visible(b is None)
        abas = Gtk.Box(halign=Gtk.Align.CENTER, margin_bottom=6)
        abas.append(Adw.ViewSwitcher(stack=self.stack, policy=Adw.ViewSwitcherPolicy.WIDE))
        tv.add_top_bar(abas)
        self.banner = Adw.Banner(title="Modo edição: alterações são gravadas no equipamento EM OPERAÇÃO. "
                                       "Confira antes de gravar.")
        tv.add_top_bar(self.banner)
        if b:
            self.banner.set_title(f"Backup de {b.dispositivo} — somente leitura. "
                                  "Para restaurar, use Comparar com equipamento.")
            self.banner.set_button_label("Comparar…")
            self.banner.connect("button-clicked", lambda *_: ui_backup.escolher_alvo(self))
            self.banner.set_revealed(True)
        # barra de pendentes
        self.barra = Gtk.ActionBar(revealed=False)
        self.lbl_pend = Gtk.Label()
        self.barra.pack_start(self.lbl_pend)
        bg = Gtk.Button(label="Gravar no equipamento")
        bg.add_css_class("destructive-action")
        bg.connect("clicked", self._gravar)
        self.barra.pack_end(bg)
        bd = Gtk.Button(label="Descartar")
        bd.connect("clicked", lambda *_: self._descartar())
        self.barra.pack_end(bd)
        tv.add_bottom_bar(self.barra)
        tv.set_content(self.stack)
        tv.set_vexpand(True)
        self.append(tv)
        self.navs = []
        mib_ok = self.nucleo.tem_netvx and eq.tipo == "vr"
        if mib_ok:
            self.chassi = AbaChassi(self)
            self.stack.add_titled_with_icon(self.chassi, "chassi", "Chassi", "computer-symbolic")
        if mib_ok and self.nucleo.mib.get("cfgSysXcTable"):
            self.conexoes = AbaConexoes(self)
            self.stack.add_titled_with_icon(self.conexoes, "conexoes", "Conexões", "media-playlist-shuffle-symbolic")
        self.alarmes = AbaAlarmes(self)
        if not b:
            self.stack.add_titled_with_icon(self.alarmes, "alarmes", "Alarmes", "dialog-warning-symbolic")
        if mib_ok:
            for raiz, rot, ico, ed in (("stat", "Status", "power-profile-performance-symbolic", False),
                                       ("cfg", "Configuração", "emblem-system-symbolic", True),
                                       ("util", "Utilitários", "applications-utilities-symbolic", True)):
                nv = NavegadorMib(self, raiz, ed)
                self.navs.append(nv)
                self.stack.add_titled_with_icon(nv, raiz, rot, ico)
        if b:
            self.stack.add_titled_with_icon(ui_backup.AbaOutros(self), "outros", "Fora da MIB",
                                            "text-x-generic-symbolic")
        self.explorador = AbaExplorador(self)
        self.stack.add_titled_with_icon(self.explorador, "explorar", "Explorador", "system-search-symbolic")

    def recarregar(self):
        self.nucleo.consultar_agora(self.eq)
        vis = self.stack.get_visible_child()
        if hasattr(vis, "recarregar"):
            vis.recarregar()

    def _modo(self, sw, _p):
        self.modo_edicao = sw.get_active()
        self.banner.set_revealed(self.modo_edicao)
        if self.conexoes:
            self.conexoes.redesenhar()
        for nv in self.navs:
            if nv.grupo:
                nv.recarregar()

    def adicionar_pendentes(self, mudancas):
        for rot, nd, oid, antigo, novo in mudancas:
            if oid in self.pendentes:
                antigo = self.pendentes[oid][3]
            if novo == antigo:
                self.pendentes.pop(oid, None)
            else:
                self.pendentes[oid] = (rot, nd, oid, antigo, novo)
        self._atualizar_barra()
        vis = self.stack.get_visible_child()
        if isinstance(vis, NavegadorMib):
            vis.recarregar()

    def adicionar_operacao(self, op):
        self.ops.append(op)
        self._atualizar_barra()
        if self.conexoes:
            self.conexoes.redesenhar()

    def remover_operacao(self, op):
        if op in self.ops:
            self.ops.remove(op)
        self._atualizar_barra()
        if self.conexoes:
            self.conexoes.redesenhar()

    def _atualizar_barra(self):
        n = len(self.pendentes) + len(self.ops)
        self.lbl_pend.set_text(f"{n} alteração pendente" if n == 1 else f"{n} alterações pendentes")
        self.barra.set_revealed(n > 0)

    def _descartar(self):
        self.pendentes.clear()
        self.ops.clear()
        if self.conexoes:
            self.conexoes.redesenhar()
        self._atualizar_barra()
        vis = self.stack.get_visible_child()
        if isinstance(vis, NavegadorMib):
            vis.recarregar()

    def _gravar(self, *_):
        mib = self.nucleo.mib
        itens = []
        for rot, nd, oid, antigo, novo in self.pendentes.values():
            _, inst = mib.lookup(oid)
            onde = ("." + ".".join(map(str, inst))) if inst and inst != (0,) else ""
            itens.append(f"• {rot}{onde}:  {mib.format_value(nd, *antigo)}  →  {mib.format_value(nd, *novo)}")
        itens += [f"• {op.descricao}" for op in self.ops]
        d = Adw.AlertDialog(heading=f"Gravar {len(itens)} alteração(ões) em {self.eq.nome}?",
                            body=f"Equipamento {self.eq.ip}, em operação.\n\n" + "\n".join(itens[:25]) +
                                 ("\n…" if len(itens) > 25 else ""))
        d.add_response("cancelar", "Cancelar")
        d.add_response("gravar", "Gravar no equipamento")
        d.set_response_appearance("gravar", Adw.ResponseAppearance.DESTRUCTIVE)
        d.set_default_response("cancelar")
        d.set_close_response("cancelar")
        d.connect("response", lambda _d, r: r == "gravar" and self._executar())
        d.present(self.janela)

    def _executar(self):
        alteracoes = list(self.pendentes.values())
        ops = list(self.ops)
        eq = self.eq
        mib = self.nucleo.mib

        def trabalho():
            cli = eq.cliente()
            ok, erros = [], []
            try:
                for rot, nd, oid, antigo, novo in alteracoes:
                    try:
                        cli.set([(oid, novo[0], novo[1])])
                        ok.append(oid)
                    except snmp.SnmpError as e:
                        erros.append(f"{rot}: {e}")
                if ops:
                    feitos, errs = executar_operacoes(cli, mib, ops)
                    ok += [op for op, _ in feitos]
                    erros += errs
            finally:
                cli.close()
            return ok, erros

        def pronto(res, err):
            no_main(self._gravado, res, err)
        self.nucleo.em_thread(trabalho, pronto)

    def _gravado(self, res, err):
        if err:
            self.janela.toast(f"Erro: {err}")
            return
        ok, erros = res
        for o in ok:
            if o in self.ops:
                self.ops.remove(o)
            else:
                self.pendentes.pop(o, None)
        self._atualizar_barra()
        if self.conexoes:
            self.conexoes.recarregar()
        self.nucleo.eventos.interno(self.eq.ip, self.eq.nome, "app.configuracao",
                                    f"{len(ok)} parâmetro(s) gravado(s) por {self.nucleo.usuario}", 0, "evento")
        if erros:
            d = Adw.AlertDialog(heading="Algumas alterações foram recusadas",
                                body="\n".join(erros[:20]))
            d.add_response("ok", "Fechar")
            d.present(self.janela)
        else:
            self.janela.toast(f"{len(ok)} alteração(ões) gravada(s) em {self.eq.nome}")
        vis = self.stack.get_visible_child()
        if hasattr(vis, "recarregar"):
            vis.recarregar()


from . import ui_backup  # noqa: E402,F401  (no fim: ui_backup usa classes deste modulo)
