# -*- coding: utf-8 -*-
"""Backups .vr do Vidiem EM: abrir (somente leitura), salvar e comparar/restaurar."""
import os
import threading
import time

from gi.repository import Adw, Gio, GLib, Gtk, Pango

from . import backup_vr, snmp
from .ui_comum import no_main, titulo_campo
from .ui_equipamento import Linha, ler_tabela, tabela_view


def filtro_vr():
    f = Gtk.FileFilter(name="Backup do Vidiem EM (*.vr)")
    f.add_pattern("*.vr")
    f.add_pattern("*.VR")
    lista = Gio.ListStore(item_type=Gtk.FileFilter)
    lista.append(f)
    todos = Gtk.FileFilter(name="Todos os arquivos")
    todos.add_pattern("*")
    lista.append(todos)
    return lista, f


# ------------------------------------------------------------------ progresso

class Progresso(Adw.Dialog):
    def __init__(self, titulo, texto):
        super().__init__(title=titulo, content_width=420, can_close=False)
        self.cancel = threading.Event()
        caixa = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_top=24, margin_bottom=24,
                        margin_start=24, margin_end=24)
        self.lbl = Gtk.Label(label=texto, xalign=0, wrap=True)
        self.barra = Gtk.ProgressBar(show_text=True)
        bc = Gtk.Button(label="Cancelar", halign=Gtk.Align.END)
        bc.connect("clicked", lambda *_: (self.cancel.set(), bc.set_sensitive(False)))
        caixa.append(self.lbl)
        caixa.append(self.barra)
        caixa.append(bc)
        tv = Adw.ToolbarView()
        hb = Adw.HeaderBar(show_end_title_buttons=False, show_start_title_buttons=False)
        tv.add_top_bar(hb)
        tv.set_content(caixa)
        self.set_child(tv)

    def avancar(self, frac, texto=None):
        def f():
            self.barra.set_fraction(max(0.0, min(1.0, frac)))
            if texto:
                self.barra.set_text(texto)
        no_main(f)

    def fechar(self):
        self.set_can_close(True)
        self.close()


# ------------------------------------------------------------------ abrir

def escolher_e_abrir(janela):
    filtros, padrao = filtro_vr()
    dlg = Gtk.FileDialog(title="Abrir backup do Vidiem EM", filters=filtros, default_filter=padrao)

    def feito(d, res):
        try:
            f = d.open_finish(res)
        except GLib.Error:
            return
        janela.abrir_backup(f.get_path())
    dlg.open(janela, None, feito)


def carregar(caminho, mib):
    """(thread) Le o .vr e sobe o agente local. Devolve (eq, backup, parar)."""
    from .dados import Equipamento
    b = backup_vr.ler(caminho, mib)
    if not b.linhas:
        raise ValueError("arquivo sem linhas de configuração (é mesmo um backup .vr do Vidiem EM?)")
    porta, parar, _ag = backup_vr.iniciar_agente(b, mib)
    nome = b.dispositivo or os.path.splitext(os.path.basename(caminho))[0]
    eq = Equipamento(id="bk" + os.urandom(4).hex(), nome=nome, ip="127.0.0.1", porta=porta, tipo="vr",
                     community="public", versao="2c", timeout_cs=100, retries=1, local=caminho)
    eq.backup = b
    return eq, b, parar


# ------------------------------------------------------------------ aba "Outros" (linhas sem MIB)

class AbaOutros(Gtk.Box):
    def __init__(self, pagina):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        b = pagina.eq.backup
        resto = [ln for ln in b.linhas if ln.node is None or ln.nota]
        txt = (f"{len(b.mapeadas())} de {len(b.linhas)} linhas do backup correspondem a objetos da MIB "
               f"e aparecem nas outras abas. As {len(resto)} restantes estão abaixo: instruções do EM, "
               "histórico de alarmes e campos de firmwares mais novos que a MIB importada.")
        lb = Gtk.Label(label=txt, xalign=0, wrap=True, margin_top=12, margin_bottom=8, margin_start=18,
                       margin_end=18)
        lb.add_css_class("dim-label")
        self.append(lb)
        linhas = [Linha([("Configuração" if ln.secao == "cfg" else "Status"), ln.chave, ln.valor,
                         ln.nota or "sem correspondência na MIB"], (), {}) for ln in resto]
        sc = Gtk.ScrolledWindow(vexpand=True, margin_start=12, margin_end=12, margin_bottom=12)
        sc.set_child(tabela_view(["Seção", "Chave", "Valor", "Observação"], linhas))
        self.append(sc)

    def recarregar(self):
        pass


# ------------------------------------------------------------------ salvar .vr de um equipamento

def salvar_vr(pagina):
    eq = pagina.eq
    nome = f"{eq.nome}_{time.strftime('%d_%m_%Y')}.vr".replace("/", "-").replace(" ", "_")
    filtros, padrao = filtro_vr()
    dlg = Gtk.FileDialog(title="Salvar backup (.vr)", initial_name=nome, filters=filtros, default_filter=padrao)

    def feito(d, res):
        try:
            f = d.save_finish(res)
        except GLib.Error:
            return
        _salvar_em(pagina, f.get_path())
    dlg.save(pagina.janela, None, feito)


def _salvar_em(pagina, caminho):
    eq, mib, janela = pagina.eq, pagina.nucleo.mib, pagina.janela
    prog = Progresso("Salvando backup", f"Lendo a configuração de {eq.nome}…")
    prog.present(janela)

    def trabalho():
        cli = eq.cliente()
        try:
            disp, fw = eq.nome, ""
            for nome in ("cfgSysGenTag", "statSysGenVersion"):
                nd = mib.get(nome)
                if nd is None:
                    continue
                try:
                    vb = cli.get_one(nd.oid + (0,))
                except snmp.SnmpError:
                    continue
                if vb[1] in (snmp.NOSUCHOBJECT, snmp.NOSUCHINSTANCE, snmp.ENDOFMIB):
                    continue
                txt = backup_vr.para_texto(nd, vb[1], vb[2]).strip()
                if nome == "cfgSysGenTag" and txt:
                    disp = txt
                elif nome == "statSysGenVersion":
                    fw = txt
            cfg, stat = backup_vr.ler_configuracao(
                cli, mib, ler_tabela, cancel=prog.cancel,
                progresso=lambda n, t, g: prog.avancar(n / max(t, 1), g))
        finally:
            cli.close()
        if prog.cancel.is_set():
            return None
        backup_vr.escrever(caminho, disp, fw, cfg, stat, mib)
        return len(cfg) + len(stat)

    def pronto(res, err):
        def f():
            prog.fechar()
            if err:
                janela.toast(f"Erro salvando o backup: {err}")
            elif res is not None:
                janela.toast(f"Backup salvo: {os.path.basename(caminho)} ({res} valores)")
        no_main(f)
    pagina.nucleo.em_thread(trabalho, pronto)


# ------------------------------------------------------------------ comparar / restaurar

def escolher_alvo(pagina):
    janela = pagina.janela
    alvos = [e for e in janela.nucleo.cadastro.itens if e.tipo == "vr"]
    if not alvos:
        janela.toast("Cadastre o NetVX de destino antes de comparar")
        return
    b = pagina.eq.backup
    d = Adw.AlertDialog(heading="Comparar backup com equipamento",
                        body=f"Backup de {b.dispositivo} ({b.data_br}, firmware {b.firmware or '?'}).\n"
                             "Só leitura: nada é gravado agora. As diferenças escolhidas viram alterações "
                             "pendentes na página do equipamento, para você conferir e gravar.")
    dd = Gtk.DropDown(model=Gtk.StringList.new([f"{e.nome}  ({e.ip})" for e in alvos]))
    nomes = [e.nome.strip().lower() for e in alvos]
    if b.dispositivo.strip().lower() in nomes:
        dd.set_selected(nomes.index(b.dispositivo.strip().lower()))
    d.set_extra_child(dd)
    d.add_response("cancelar", "Cancelar")
    d.add_response("comparar", "Comparar")
    d.set_response_appearance("comparar", Adw.ResponseAppearance.SUGGESTED)
    d.set_default_response("comparar")
    d.set_close_response("cancelar")
    d.connect("response", lambda _d, r: r == "comparar" and _comparar(pagina, alvos[dd.get_selected()]))
    d.present(janela)


def _comparar(pagina, alvo):
    janela = pagina.janela
    b = pagina.eq.backup
    prog = Progresso("Comparando", f"Lendo {alvo.nome} ({alvo.ip})…")
    prog.present(janela)

    def trabalho():
        cli = alvo.cliente()
        try:
            return backup_vr.comparar(b, cli, cancel=prog.cancel,
                                      progresso=lambda i, t: prog.avancar(i / max(t, 1), f"{i} de {t}"))
        finally:
            cli.close()

    def pronto(res, err):
        def f():
            prog.fechar()
            if err:
                janela.toast(f"Erro lendo {alvo.nome}: {err}")
            elif not prog.cancel.is_set():
                DialogoDiferencas(pagina, alvo, *res).present(janela)
        no_main(f)
    pagina.nucleo.em_thread(trabalho, pronto)


class DialogoDiferencas(Adw.Dialog):
    LIMITE = 1500

    def __init__(self, pagina, alvo, difs, total):
        super().__init__(title=f"Backup × {alvo.nome}", content_width=900, content_height=640)
        self.pagina, self.alvo = pagina, alvo
        self.mib = pagina.nucleo.mib
        self.difs = difs
        self.checks = []
        tv = Adw.ToolbarView()
        hb = Adw.HeaderBar()
        tv.add_top_bar(hb)
        restauraveis = [x for x in difs if not x.ausente]
        ausentes = len(difs) - len(restauraveis)
        resumo = Gtk.Label(xalign=0, wrap=True, margin_top=10, margin_bottom=6, margin_start=18, margin_end=18)
        if not difs:
            resumo.set_text(f"{total} parâmetros comparados: o equipamento está igual ao backup.")
        else:
            resumo.set_text(f"{total} parâmetros comparados · {len(restauraveis)} diferentes"
                            + (f" · {ausentes} não existem no equipamento (módulo ou linha de tabela ausente; "
                               "não dá para restaurar só com SET)" if ausentes else "")
                            + ". Cross-conexões e criação de linhas de tabela ficam de fora: use a aba Conexões.")
        tv.add_top_bar(resumo)
        self.busca = Gtk.SearchEntry(placeholder_text="Filtrar (ex.: slot.12, Aspect, enc.1)", margin_start=18,
                                     margin_end=18, margin_bottom=6)
        self.busca.connect("search-changed", lambda *_: self.lista.invalidate_filter())
        tv.add_top_bar(self.busca)
        self.lista = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self.lista.add_css_class("boxed-list")
        self.lista.set_filter_func(self._filtro)
        for x in difs[:self.LIMITE]:
            self.lista.append(self._linha(x))
        sc = Gtk.ScrolledWindow(vexpand=True)
        cl = Adw.Clamp(maximum_size=1000, margin_start=12, margin_end=12, margin_top=6, margin_bottom=12)
        cl.set_child(self.lista)
        sc.set_child(cl)
        tv.set_content(sc)
        barra = Gtk.ActionBar()
        self.todas = Gtk.CheckButton(label="Selecionar todas")
        self.todas.connect("toggled", self._todas)
        barra.pack_start(self.todas)
        self.lbl = Gtk.Label()
        barra.pack_start(self.lbl)
        self.bt = Gtk.Button(label=f"Levar para {alvo.nome}")
        self.bt.add_css_class("suggested-action")
        self.bt.connect("clicked", self._levar)
        barra.pack_end(self.bt)
        if difs:
            tv.add_bottom_bar(barra)
        self.set_child(tv)
        self._contar()

    def _linha(self, x):
        ln = x.linha
        row = Gtk.ListBoxRow(activatable=not x.ausente)
        row.texto = (ln.chave + " " + ln.node.name).lower()
        caixa = Gtk.Box(spacing=12, margin_top=6, margin_bottom=6, margin_start=10, margin_end=10)
        ck = Gtk.CheckButton(valign=Gtk.Align.CENTER, sensitive=not x.ausente)
        ck.dif = x
        ck.connect("toggled", lambda *_: self._contar())
        if not x.ausente:
            self.checks.append(ck)
        caixa.append(ck)
        tx = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True)
        t = Gtk.Label(label=ln.chave, xalign=0, ellipsize=Pango.EllipsizeMode.MIDDLE)
        t.add_css_class("monospace")
        tx.append(t)
        s = Gtk.Label(label=titulo_campo(ln.node.name, ""), xalign=0)
        s.add_css_class("caption")
        s.add_css_class("dim-label")
        tx.append(s)
        caixa.append(tx)
        atual = "não existe" if x.ausente else self.mib.format_value(ln.node, *x.atual)
        va = Gtk.Label(label=atual, xalign=1, ellipsize=Pango.EllipsizeMode.END, max_width_chars=26)
        va.add_css_class("dim-label")
        caixa.append(va)
        caixa.append(Gtk.Image(icon_name="go-next-symbolic"))
        vn = Gtk.Label(label=self.mib.format_value(ln.node, *x.novo), xalign=0, ellipsize=Pango.EllipsizeMode.END,
                       max_width_chars=26, width_chars=14)
        vn.add_css_class("heading")
        caixa.append(vn)
        row.set_child(caixa)
        row.connect("activate", lambda *_: ck.set_active(not ck.get_active()))
        return row

    def _filtro(self, row):
        q = self.busca.get_text().strip().lower()
        return not q or q in getattr(row, "texto", "")

    def _todas(self, ck):
        for c in self.checks:
            if c.get_parent().get_parent().get_child_visible():
                c.set_active(ck.get_active())

    def _contar(self):
        n = sum(c.get_active() for c in self.checks)
        self.lbl.set_text(f"{n} selecionada(s)")
        self.bt.set_sensitive(n > 0)

    def _levar(self, *_):
        mud = []
        for c in self.checks:
            if c.get_active():
                x = c.dif
                mud.append((titulo_campo(x.linha.node.name, ""), x.linha.node, x.linha.oid, x.atual, x.novo))
        self.close()
        janela = self.pagina.janela
        pg = janela.abrir_equipamento(self.alvo)
        pe = pg.get_child()
        pe.sw_edicao.set_active(True)
        pe.adicionar_pendentes(mud)
        janela.toast(f"{len(mud)} alteração(ões) pendente(s) em {self.alvo.nome}: confira e grave")

