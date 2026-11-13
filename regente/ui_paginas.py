# -*- coding: utf-8 -*-
"""Paginas gerais: Painel, Alarmes ativos e Historico."""
import os
import time

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk  # noqa: E402

from . import dados  # noqa: E402
from .ui_comum import dot, led, limpar, pill_sev, quando, status_page, toolbar, uptime_txt  # noqa: E402

LED_ROTULOS = (("statSysGenLedSystem", "Sistema"), ("statSysGenLedModule", "Módulo"),
               ("statSysGenLedInput", "Entrada"), ("statSysGenLedAlarm", "Alarme"))


def abrir_ajuda(janela, ev, nucleo):
    html = ev.get("html")
    if html and os.path.isfile(html):
        Gio.AppInfo.launch_default_for_uri(GLib.filename_to_uri(html), None)
        return
    nd = nucleo.mib.get(ev.get("nome") or "")
    corpo = " ".join(nd.description.split()) if nd and nd.description else "Sem descrição disponível para esta trap."
    d = Adw.AlertDialog(heading=ev.get("nome") or "Evento", body=corpo)
    d.add_response("ok", "Fechar")
    d.present(janela)


def linha_evento(ev, nucleo, janela, ao_reconhecer=None, mostrar_estado=False):
    row = Gtk.ListBoxRow(activatable=False)
    box = Gtk.Box(spacing=12, margin_start=6, margin_end=12, margin_top=4, margin_bottom=4)
    bar = Gtk.Box()
    bar.add_css_class("sevbar")
    bar.add_css_class(dados.SEV_CSS.get(ev["severidade"], "sev-info"))
    box.append(bar)
    txt = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True, margin_top=6, margin_bottom=6)
    t = Gtk.Label(label=ev["mensagem"], xalign=0, wrap=True, selectable=True)
    t.add_css_class("heading")
    sub = f"{ev['equipamento']}  ·  {ev['ip']}  ·  {quando(ev['ts'])}"
    if mostrar_estado:
        if ev["tipo"] == "raise":
            sub += "  ·  " + ("reconhecido" + (f" por {ev['reconhecido_por']}" if ev["reconhecido_por"] else "")
                              if ev["reconhecido"] else "ATIVO")
        elif ev["tipo"] == "clear":
            sub += "  ·  normalizado"
    s = Gtk.Label(label=sub, xalign=0, wrap=True)
    s.add_css_class("dim-label")
    s.add_css_class("caption")
    txt.append(t)
    txt.append(s)
    box.append(txt)
    box.append(pill_sev(ev["severidade"]))
    if ev.get("trapoid") != "app":
        b = Gtk.Button(icon_name="help-about-symbolic", tooltip_text="Descrição da trap", valign=Gtk.Align.CENTER)
        b.add_css_class("flat")
        b.connect("clicked", lambda *_: abrir_ajuda(janela, ev, nucleo))
        box.append(b)
    if ao_reconhecer and ev["tipo"] == "raise" and not ev["reconhecido"]:
        b = Gtk.Button(label="Reconhecer", valign=Gtk.Align.CENTER)
        b.connect("clicked", lambda *_: ao_reconhecer([ev["id"]]))
        box.append(b)
    row.set_child(box)
    return row


# ------------------------------------------------------------------ painel

class Painel(Gtk.Box):
    def __init__(self, janela):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.janela = janela
        self.nucleo = janela.nucleo
        tv, hb = toolbar("Painel", "Visão geral dos equipamentos")
        b = Gtk.Button(icon_name="view-refresh-symbolic", tooltip_text="Consultar todos agora")
        b.connect("clicked", lambda *_: [self.nucleo.consultar_agora(e) for e in self.nucleo.cadastro.itens])
        hb.pack_end(b)
        self.append(tv)
        tv.set_vexpand(True)
        sc = Gtk.ScrolledWindow(vexpand=True)
        clamp = Adw.Clamp(maximum_size=1400, tightening_threshold=1000)
        self.raiz = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24, margin_top=24, margin_bottom=24,
                            margin_start=18, margin_end=18)
        clamp.set_child(self.raiz)
        sc.set_child(clamp)
        tv.set_content(sc)
        self.resumo = Gtk.Box(spacing=12, homogeneous=True)
        self.raiz.append(self.resumo)
        self.flow = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, column_spacing=12, row_spacing=12,
                                min_children_per_line=1, max_children_per_line=4, homogeneous=True)
        self.raiz.append(self.flow)
        self.vazio = status_page("network-server-symbolic", "Nenhum equipamento cadastrado",
                                 "Use o botão + na barra lateral para cadastrar, ou importe os dispositivos do Vidiem EM.")
        self.raiz.append(self.vazio)
        self.atualizar()

    def _tile(self, numero, rotulo, css=None):
        f = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        f.add_css_class("card")
        f.add_css_class("eq-card")
        n = Gtk.Label(label=str(numero), xalign=0)
        n.add_css_class("big-number")
        if css and numero:
            n.add_css_class(css)
        f.append(n)
        lb = Gtk.Label(label=rotulo, xalign=0)
        lb.add_css_class("dim-label")
        f.append(lb)
        return f

    def atualizar(self):
        nuc = self.nucleo
        eqs = nuc.cadastro.itens
        cont = nuc.eventos.contagem()
        tot = {}
        for porip in cont.values():
            for s, n in porip.items():
                tot[s] = tot.get(s, 0) + n
        online = sum(1 for e in eqs if nuc.estados.get(e.id) and nuc.estados[e.id].online)
        limpar(self.resumo)
        self.resumo.append(self._tile(f"{online}/{len(eqs)}", "equipamentos respondendo"))
        self.resumo.append(self._tile(tot.get(4, 0), "alarmes críticos", "error"))
        self.resumo.append(self._tile(tot.get(3, 0), "alarmes maiores", "warning"))
        self.resumo.append(self._tile(tot.get(2, 0) + tot.get(1, 0), "menores e avisos"))
        limpar(self.flow)
        self.vazio.set_visible(not eqs)
        for e in eqs:
            self.flow.append(self._card(e, nuc.estados.get(e.id), cont.get(e.ip, {})))

    def _card(self, e, st, cont):
        btn = Gtk.Button()
        btn.add_css_class("card")
        btn.add_css_class("eq-card")
        if st and st.online is False:
            btn.add_css_class("offline")
        btn.connect("clicked", lambda *_: self.janela.abrir_equipamento(e))
        v = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        top = Gtk.Box(spacing=8)
        top.append(dot(st.online if st else None))
        n = Gtk.Label(label=e.nome, xalign=0, hexpand=True, ellipsize=3)
        n.add_css_class("nome")
        top.append(n)
        v.append(top)
        info = (st.info.get("statSysGenFwTitle") or e.tipo_nome) if st else e.tipo_nome
        sub = Gtk.Label(label=f"{e.ip}  ·  {e.tipo_nome}", xalign=0)
        sub.add_css_class("dim-label")
        v.append(sub)
        if st and st.leds:
            leds = Gtk.Box(spacing=14)
            for nome, rot in LED_ROTULOS:
                if nome in st.leds:
                    b = Gtk.Box(spacing=5)
                    b.append(led(st.leds[nome]))
                    lb = Gtk.Label(label=rot)
                    lb.add_css_class("caption")
                    b.append(lb)
                    leds.append(b)
            v.append(leds)
        if st and st.online:
            det = f"No ar há {uptime_txt(st.uptime)}"
            if st.info.get("statSysGenVersion"):
                det += f"  ·  firmware {st.info['statSysGenVersion']}"
        elif st and st.online is False:
            det = st.erro or "Sem comunicação"
        else:
            det = "Consultando…"
        d = Gtk.Label(label=det, xalign=0, wrap=True)
        d.add_css_class("caption")
        v.append(d)
        al = Gtk.Box(spacing=6)
        for s in (4, 3, 2, 1):
            if cont.get(s):
                p = pill_sev(s)
                p.set_label(f"{cont[s]} {dados.SEVERIDADES[s].lower()}")
                al.append(p)
        if st and st.alarmes_eq:
            eqal = Gtk.Label(label=f"{st.alarmes_eq} alarme(s) ativo(s) no equipamento", xalign=0)
            eqal.add_css_class("warning")
            eqal.add_css_class("caption")
            al.append(eqal)
        elif not any(cont.values()) and st and st.online:
            ok = Gtk.Label(label="Sem alarmes ativos", xalign=0)
            ok.add_css_class("success")
            ok.add_css_class("caption")
            al.append(ok)
        v.append(al)
        del info
        btn.set_child(v)
        return btn


# ------------------------------------------------------------------ alarmes / historico

class ListaEventos(Gtk.Box):
    def __init__(self, janela, historico=False):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.janela = janela
        self.nucleo = janela.nucleo
        self.historico = historico
        titulo = "Histórico de eventos" if historico else "Alarmes ativos"
        tv, hb = toolbar(titulo, "Traps recebidas e eventos de comunicação" if historico else
                         "Alarmes ainda não normalizados nem reconhecidos")
        self.append(tv)
        tv.set_vexpand(True)
        self.busca = Gtk.SearchEntry(placeholder_text="Filtrar por texto, equipamento ou IP")
        self.busca.connect("search-changed", lambda *_: self.atualizar())
        if historico:
            self.periodo = Gtk.DropDown.new_from_strings(["Últimas 24 h", "Últimos 7 dias", "Últimos 30 dias", "Tudo"])
            self.periodo.set_selected(1)
            self.periodo.connect("notify::selected", lambda *_: self.atualizar())
            hb.pack_start(self.periodo)
            b = Gtk.Button(icon_name="document-save-symbolic", tooltip_text="Exportar CSV")
            b.connect("clicked", self._exportar)
            hb.pack_end(b)
        else:
            b = Gtk.Button(label="Reconhecer todos")
            b.connect("clicked", lambda *_: self._reconhecer([r["id"] for r in self.linhas]))
            hb.pack_end(b)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_top=12, margin_bottom=12,
                      margin_start=12, margin_end=12)
        box.append(self.busca)
        self.lista = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self.lista.add_css_class("boxed-list")
        box.append(self.lista)
        self.vazio = status_page("emblem-ok-symbolic" if not historico else "document-open-recent-symbolic",
                                 "Nenhum alarme ativo" if not historico else "Nenhum evento no período",
                                 "Tudo normal nos equipamentos monitorados." if not historico else "")
        box.append(self.vazio)
        sc = Gtk.ScrolledWindow(vexpand=True)
        clamp = Adw.Clamp(maximum_size=1300)
        clamp.set_child(box)
        sc.set_child(clamp)
        tv.set_content(sc)
        self.linhas = []
        self.atualizar()

    def atualizar(self):
        texto = self.busca.get_text().strip()
        if self.historico:
            dias = [1, 7, 30, None][self.periodo.get_selected()]
            desde = time.time() - dias * 86400 if dias else None
            self.linhas = self.nucleo.eventos.historico(texto, desde=desde, limite=800)
        else:
            self.linhas = [r for r in self.nucleo.eventos.ativos()
                           if not texto or texto.lower() in (r["mensagem"] + r["equipamento"] + r["ip"]).lower()]
        limpar(self.lista)
        for ev in self.linhas:
            self.lista.append(linha_evento(ev, self.nucleo, self.janela,
                                           None if self.historico else self._reconhecer, self.historico))
        self.lista.set_visible(bool(self.linhas))
        self.vazio.set_visible(not self.linhas)

    def _reconhecer(self, ids):
        if ids:
            self.nucleo.eventos.reconhecer(ids, self.nucleo.usuario)
            self.janela.eventos_mudaram()

    def _exportar(self, *_):
        dlg = Gtk.FileDialog(initial_name=f"eventos-regente-{time.strftime('%Y%m%d-%H%M')}.csv")

        def feito(d, res):
            try:
                f = d.save_finish(res)
            except GLib.Error:
                return
            self.nucleo.eventos.exportar_csv(f.get_path(), self.linhas)
            self.janela.toast(f"Exportado: {os.path.basename(f.get_path())}")
        dlg.save(self.janela, None, feito)
