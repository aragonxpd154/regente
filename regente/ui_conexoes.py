# -*- coding: utf-8 -*-
"""Aba Conexoes: cross-conexoes do NetVX com arrastar e soltar (origem -> destino)."""
import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, GLib, GObject, Gtk, Pango  # noqa: E402

from . import conexoes as cx  # noqa: E402
from . import snmp  # noqa: E402
from .ui_comum import limpar, no_main, status_page  # noqa: E402

CSS_CONEXOES = """
.drop-ok   { box-shadow: inset 0 0 0 2px @accent_color; background: alpha(@accent_color, 0.12); }
.drop-erro { box-shadow: inset 0 0 0 2px #e01b24; background: alpha(#e01b24, 0.08); }
.xc-pendente { background: alpha(@accent_color, 0.08); }
.xc-apagar { opacity: 0.5; }
.xc-ponto { font-weight: 700; }
.estado-pill { border-radius: 999px; padding: 1px 9px; font-size: 0.8em; font-weight: 700; }
.estado-ativa   { background: alpha(#2ec27e, 0.2); color: #26a269; }
.estado-reserva { background: alpha(#62a0ea, 0.2); color: #1c71d8; }
.estado-inativa { background: alpha(currentColor, 0.1); }
.estado-nova    { background: @accent_bg_color; color: @accent_fg_color; }
.pane-titulo { font-weight: 800; }
"""


def pill(texto, css):
    lb = Gtk.Label(label=texto, valign=Gtk.Align.CENTER)
    lb.add_css_class("estado-pill")
    lb.add_css_class(css)
    return lb


class AssistenteConexao(Adw.Dialog):
    """Assistente de nova conexao (como o Connection Wizard do EM)."""

    def __init__(self, aba, origem=None, destino=None):
        super().__init__(title="Nova conexão", content_width=560)
        self.aba = aba
        self.mapa = aba.mapa
        tv = Adw.ToolbarView()
        hb = Adw.HeaderBar(show_end_title_buttons=False, show_start_title_buttons=False)
        c = Gtk.Button(label="Cancelar")
        c.connect("clicked", lambda *_: self.close())
        hb.pack_start(c)
        self.ok = Gtk.Button(label="Adicionar às alterações")
        self.ok.add_css_class("suggested-action")
        self.ok.connect("clicked", self._ok)
        hb.pack_end(self.ok)
        tv.add_top_bar(hb)
        page = Adw.PreferencesPage()
        g = Adw.PreferencesGroup(description="A conexão fica pendente até você clicar em “Gravar no equipamento”.")
        page.add(g)
        pts = sorted(self.mapa.pontos.values(), key=lambda p: (p.slot, p.canal))
        self.origens = [p for p in pts if p.origem]
        self.destinos = [p for p in pts if p.destino]

        def modelo(lista):
            return Gtk.StringList.new([f"{p.nome} — {p.rotulo}" for p in lista])
        self.c_origem = Adw.ComboRow(title="Origem", model=modelo(self.origens))
        self.c_destino = Adw.ComboRow(title="Destino", model=modelo(self.destinos))
        if origem in [p.chave for p in self.origens]:
            self.c_origem.set_selected([p.chave for p in self.origens].index(origem))
        if destino in [p.chave for p in self.destinos]:
            self.c_destino.set_selected([p.chave for p in self.destinos].index(destino))
        g.add(self.c_origem)
        g.add(self.c_destino)
        self.tag = Adw.EntryRow(title="Nome (tag) da conexão — até 31 caracteres")
        g.add(self.tag)
        self.g2 = Adw.PreferencesGroup(title="O destino já está em uso")
        self.modo = Adw.ComboRow(title="O que fazer")
        self.g2.add(self.modo)
        page.add(self.g2)
        self.msg = Gtk.Label(wrap=True, xalign=0, margin_start=18, margin_end=18, margin_bottom=12)
        cx_ = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        page.set_vexpand(True)
        cx_.append(page)
        cx_.append(self.msg)
        tv.set_content(cx_)
        self.set_child(tv)
        self.set_content_height(560)
        self._tag_auto = True
        self.tag.connect("changed", self._tag_editada)
        self.c_origem.connect("notify::selected", lambda *_: self._atualizar())
        self.c_destino.connect("notify::selected", lambda *_: self._atualizar())
        self.modo.connect("notify::selected", lambda *_: self._validar())
        self._atualizar()

    def _sel(self):
        o = self.origens[self.c_origem.get_selected()] if self.origens else None
        d = self.destinos[self.c_destino.get_selected()] if self.destinos else None
        return o, d

    def _tag_editada(self, *_):
        if not getattr(self, "_mudando_tag", False):
            self._tag_auto = False
        self._validar()

    def _atualizar(self):
        o, d = self._sel()
        if not o or not d:
            return
        if self._tag_auto:
            self._mudando_tag = True
            self.tag.set_text(f"{o.rotulo} p/ {d.rotulo}"[:31])
            self._mudando_tag = False
        prin = self.aba.principais_efetivas(d.chave)
        res = self.aba.reservas_efetivas(d.chave)
        self.opcoes = []
        if prin:
            nomes = ", ".join(f"“{x.tag or x.indice}”" for x in prin)
            self.g2.set_description(f"{d.nome} já recebe {nomes}.")
            self.opcoes.append(("substituir", f"Substituir (apaga {nomes})"))
            if not res:
                self.opcoes.append(("revertiva", "Criar como reserva revertiva (volta sozinha)"))
                self.opcoes.append(("secundaria", "Criar como reserva secundária (volta manual)"))
            self.g2.set_visible(True)
        else:
            self.g2.set_visible(False)
        self.modo.set_model(Gtk.StringList.new([t for _, t in self.opcoes] or ["—"]))
        self._validar()

    def _validar(self):
        o, d = self._sel()
        if not o or not d:
            self.ok.set_sensitive(False)
            return
        erros, avisos = self.aba.verificar(o.chave, d.chave)
        tag = self.tag.get_text()
        if len(tag.encode("utf-8")) > 31:
            erros.append("O nome passa de 31 caracteres.")
        txt = "\n".join([f"⛔ {e}" for e in erros] + [f"⚠ {a}" for a in avisos])
        self.msg.set_text(txt)
        self.msg.set_css_classes(["error"] if erros else ["warning"] if avisos else [])
        self.ok.set_sensitive(not erros)

    def _ok(self, *_):
        o, d = self._sel()
        modo = self.opcoes[self.modo.get_selected()][0] if self.opcoes else "nova"
        papel = {"revertiva": 1, "secundaria": 2}.get(modo, 0)
        substituir = [x.indice for x in self.aba.principais_efetivas(d.chave)] if modo == "substituir" else []
        tag = self.tag.get_text().strip()
        desc = f"Criar “{tag}”: {o.nome} ({o.rotulo}) → {d.nome} ({d.rotulo})"
        if papel:
            desc += f"  [{cx.PAPEIS[papel]}]"
        if substituir:
            desc += f"  substituindo a conexão {', '.join(map(str, substituir))}"
        op = cx.Operacao("criar", desc, sslot=o.slot, schan=o.canal, dslot=d.slot, dchan=d.canal,
                         tag=tag, papel=papel, substituir=substituir)
        op.origem, op.destino = o.chave, d.chave
        self.close()
        self.aba.pagina.adicionar_operacao(op)


class AbaConexoes(Gtk.Box):
    def __init__(self, pagina):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.pagina = pagina
        self.nucleo = pagina.nucleo
        self.mib = self.nucleo.mib
        self.mapa = None
        self.arrastando = None
        self.filtro = None
        prov = Gtk.CssProvider()
        prov.load_from_string(CSS_CONEXOES) if hasattr(prov, "load_from_string") else prov.load_from_data(
            CSS_CONEXOES.encode())
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), prov,
                                                  Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        barra = Gtk.Box(spacing=8, margin_start=12, margin_end=12, margin_top=10, margin_bottom=6)
        self.info = Gtk.Label(xalign=0, hexpand=True, wrap=True, width_chars=20)
        self.info.add_css_class("dim-label")
        barra.append(self.info)
        self.b_filtro = Gtk.Button(label="Mostrar todas", visible=False)
        self.b_filtro.connect("clicked", lambda *_: self._filtrar(None))
        barra.append(self.b_filtro)
        self.b_nova = Gtk.Button(label="Nova conexão…")
        self.b_nova.add_css_class("suggested-action")
        self.b_nova.connect("clicked", lambda *_: self._assistente())
        barra.append(self.b_nova)
        self.append(barra)
        self.stack = Gtk.Stack(vexpand=True)
        self.stack.add_named(status_page("content-loading-symbolic", "Lendo conexões…"), "lendo")
        self.erro = status_page("network-offline-symbolic", "Não foi possível ler as conexões")
        self.stack.add_named(self.erro, "erro")
        corpo = Gtk.Box(spacing=12, margin_start=12, margin_end=12, margin_bottom=12, homogeneous=False)
        self.l_origens, po = self._painel("Origens", "Arraste uma origem até um destino")
        self.l_conexoes, pc = self._painel("Conexões", "")
        self.l_destinos, pd = self._painel("Destinos", "Solte aqui a origem")
        po.set_size_request(215, -1)
        pd.set_size_request(215, -1)
        pc.set_hexpand(True)
        corpo.append(po)
        corpo.append(pc)
        corpo.append(pd)
        self.stack.add_named(corpo, "ok")
        self.append(self.stack)
        self.recarregar()

    def _painel(self, titulo, dica):
        b = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        t = Gtk.Label(label=titulo, xalign=0)
        t.add_css_class("pane-titulo")
        b.append(t)
        if dica:
            d = Gtk.Label(label=dica, xalign=0)
            d.add_css_class("caption")
            d.add_css_class("dim-label")
            b.append(d)
        lb = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        lb.add_css_class("boxed-list")
        sc = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        sc.set_child(lb)
        b.append(sc)
        return lb, b

    # ------------------------------------------------------------ dados
    def recarregar(self):
        from .ui_equipamento import ler_tabela
        self.stack.set_visible_child_name("lendo")
        eq = self.pagina.eq

        def trabalho():
            cli = eq.cliente()
            try:
                return cx.ler_mapa(cli, self.mib, ler_tabela)
            finally:
                cli.close()
        self.nucleo.em_thread(trabalho, lambda r, e: no_main(self._carregado, r, e))

    def _carregado(self, mapa, err):
        if err:
            self.erro.set_description(str(err))
            self.stack.set_visible_child_name("erro")
            return
        self.mapa = mapa
        self.redesenhar()
        self.stack.set_visible_child_name("ok")

    # visao "efetiva" = equipamento + alteracoes pendentes
    def _ops(self):
        return [o for o in self.pagina.ops]

    def _apagadas(self):
        out = set()
        for o in self._ops():
            if o.tipo == "apagar":
                out.add(o.kw["indice"])
            elif o.tipo == "criar":
                out.update(o.kw.get("substituir", []))
        return out

    def principais_efetivas(self, destino):
        ap = self._apagadas()
        return [x for x in self.mapa.principais(destino) if x.indice not in ap]

    def reservas_efetivas(self, destino):
        ap = self._apagadas()
        res = [x for x in self.mapa.reserva_existente(destino) if x.indice not in ap]
        res += [o for o in self._ops() if o.tipo == "criar" and o.destino == destino and o.kw["papel"]]
        return res

    def verificar(self, origem, destino):
        erros, avisos = self.mapa.verificar(origem, destino)
        ap = self._apagadas()
        if any(x.destino == destino and x.indice in ap for x in self.mapa.da_origem(origem)):
            erros = [e for e in erros if not e.startswith("Já existe")]
        novas = [o for o in self._ops() if o.tipo == "criar"]
        if any(o.origem == origem and o.destino == destino for o in novas):
            erros.append("Essa conexão já está nas alterações pendentes.")
        total = len([x for x in self.mapa.da_origem(origem) if x.indice not in ap]) + \
            sum(1 for o in novas if o.origem == origem)
        if total >= cx.MAX_POR_ORIGEM and not any(e.startswith("A origem já tem") for e in erros):
            erros.append(f"A origem já tem {cx.MAX_POR_ORIGEM} conexões (limite do NetVX).")
        return erros, avisos

    # ------------------------------------------------------------ desenho
    def redesenhar(self):
        if not self.mapa:
            return
        m = self.mapa
        ed = self.pagina.modo_edicao
        n_at = sum(1 for x in m.conexoes if x.estado == 1)
        self.info.set_text(f"{len(m.conexoes)} conexões ({n_at} ativas) · {len(m.pontos)} pontos · "
                           f"limite {m.max}" + ("" if ed else "  —  ligue o Modo edição para criar ou alterar"))
        self.b_nova.set_sensitive(ed)
        for lb in (self.l_origens, self.l_conexoes, self.l_destinos):
            limpar(lb)
        pts = sorted(m.pontos.values(), key=lambda p: (p.slot, p.canal))
        for lb, lista, papel in ((self.l_origens, [p for p in pts if p.origem], "origem"),
                                 (self.l_destinos, [p for p in pts if p.destino], "destino")):
            slot_atual = None
            for p in lista:
                if p.slot != slot_atual:
                    slot_atual = p.slot
                    h = Gtk.ListBoxRow(activatable=False, selectable=False)
                    lab = Gtk.Label(label=f"SLOT {p.slot}" + (f" · {p.modulo}" if p.modulo else ""), xalign=0,
                                    margin_start=12, margin_top=8, margin_bottom=2)
                    lab.add_css_class("caption-heading")
                    lab.add_css_class("dim-label")
                    h.set_child(lab)
                    lb.append(h)
                lb.append(self._linha_ponto(p, papel))
        xcs = sorted(m.conexoes, key=lambda x: (x.dslot, x.dchan, x.papel, x.indice))
        ap = self._apagadas()
        renomes = {o.kw["indice"]: o.kw["tag"] for o in self._ops() if o.tipo == "renomear"}
        estados = {o.kw["indice"]: o.kw["estado"] for o in self._ops() if o.tipo == "estado"}
        n = 0
        for x in xcs:
            if self.filtro and self.filtro not in (x.origem, x.destino):
                continue
            self.l_conexoes.append(self._linha_xc(x, x.indice in ap, renomes.get(x.indice), estados.get(x.indice)))
            n += 1
        for o in self._ops():
            if o.tipo == "criar" and (not self.filtro or self.filtro in (o.origem, o.destino)):
                self.l_conexoes.append(self._linha_nova(o))
                n += 1
        if not n:
            r = Adw.ActionRow(title="Nenhuma conexão" + (" neste ponto" if self.filtro else ""))
            self.l_conexoes.append(r)

    def _linha_ponto(self, p, papel):
        r = Adw.ActionRow(title=p.rotulo, subtitle=f"{cx.TIPO_NOME.get(p.tipo, 'Canal')} {p.canal}" +
                          (f" · {p.detalhe}" if p.detalhe and p.detalhe != p.rotulo else ""))
        r.set_title_lines(1)
        r.set_subtitle_lines(1)
        r.add_prefix(Gtk.Image(icon_name=cx.TIPO_ICONE.get(p.tipo, "dialog-question-symbolic")))
        n = len(self.mapa.da_origem(p.chave) if papel == "origem" else self.mapa.do_destino(p.chave))
        if not p.ativo:
            r.add_suffix(pill("inativo", "estado-inativa"))
        if n:
            r.add_suffix(pill(f"{n}", "estado-ativa"))
        r.set_activatable(True)
        r.connect("activated", lambda *_: self._filtrar(p.chave))
        r.dica = f"{p.nome}\nClique para ver só as conexões deste ponto" + \
            ("\nArraste até um destino para conectar" if papel == "origem" else "")
        r.set_tooltip_text(r.dica)
        r.chave = p.chave
        if papel == "origem":
            src = Gtk.DragSource(actions=Gdk.DragAction.COPY)
            src.connect("prepare", self._preparar, p)
            src.connect("drag-begin", lambda s, d, row=r: s.set_icon(Gtk.WidgetPaintable.new(row), 20, 20))
            src.connect("drag-end", lambda *_: self._fim_arraste())
            r.add_controller(src)
        else:
            alvo = Gtk.DropTarget.new(GObject.TYPE_STRING, Gdk.DragAction.COPY)
            alvo.connect("enter", self._entrar, r, p)
            alvo.connect("leave", lambda *_a, row=r: self._sair(row))
            alvo.connect("drop", self._soltar, r, p)
            r.add_controller(alvo)
        return r

    def _linha_xc(self, x, apagar, novo_tag, novo_estado):
        m = self.mapa
        o, d = m.ponto(x.origem), m.ponto(x.destino)
        row = Gtk.ListBoxRow(activatable=False)
        if apagar:
            row.add_css_class("xc-apagar")
        if novo_tag is not None or novo_estado is not None:
            row.add_css_class("xc-pendente")
        b = Gtk.Box(spacing=10, margin_start=12, margin_end=8, margin_top=8, margin_bottom=8)
        num = Gtk.Label(label=f"{x.indice}", width_chars=3, xalign=1)
        num.add_css_class("dim-label")
        b.append(num)
        b.append(self._bloco(o))
        b.append(Gtk.Image(icon_name="go-next-symbolic"))
        b.append(self._bloco(d))
        meio = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True, spacing=2)
        t = Gtk.Label(label=(novo_tag if novo_tag is not None else x.tag) or "(sem nome)", xalign=0,
                      ellipsize=Pango.EllipsizeMode.END, width_chars=8)
        t.set_tooltip_text(t.get_label())
        meio.append(t)
        sub = Gtk.Label(label=(f"antes: {x.tag}" if novo_tag is not None else cx.PAPEIS.get(x.papel, "")),
                        xalign=0, ellipsize=Pango.EllipsizeMode.END)
        sub.add_css_class("caption")
        sub.add_css_class("dim-label")
        meio.append(sub)
        b.append(meio)
        est = novo_estado if novo_estado is not None else x.estado
        if apagar:
            b.append(pill("apagar", "estado-nova"))
        else:
            b.append(pill(cx.ESTADOS.get(est, "?"), "estado-nova" if novo_estado is not None else
                          {1: "estado-ativa", 5: "estado-reserva"}.get(est, "estado-inativa")))
        minhas = [o for o in self._ops() if o.tipo in ("apagar", "renomear", "estado")
                  and o.kw.get("indice") == x.indice]
        if minhas:
            un = Gtk.Button(icon_name="edit-undo-symbolic", tooltip_text="Desfazer", valign=Gtk.Align.CENTER)
            un.add_css_class("flat")
            un.connect("clicked", lambda *_: [self.pagina.remover_operacao(o) for o in minhas])
            b.append(un)
        elif not apagar and self.pagina.modo_edicao:
            b.append(self._menu_xc(x))
        row.set_child(b)
        return row

    def _linha_nova(self, op):
        m = self.mapa
        o, d = m.ponto(op.origem), m.ponto(op.destino)
        row = Gtk.ListBoxRow(activatable=False)
        row.add_css_class("xc-pendente")
        b = Gtk.Box(spacing=10, margin_start=12, margin_end=8, margin_top=8, margin_bottom=8)
        num = Gtk.Label(label="+", width_chars=3, xalign=1)
        b.append(num)
        b.append(self._bloco(o))
        b.append(Gtk.Image(icon_name="go-next-symbolic"))
        b.append(self._bloco(d))
        meio = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True, spacing=2)
        meio.append(Gtk.Label(label=op.kw["tag"] or "(sem nome)", xalign=0, ellipsize=Pango.EllipsizeMode.END,
                              width_chars=8))
        sub = Gtk.Label(label=cx.PAPEIS[op.kw["papel"]] + (" · substitui " + ", ".join(map(str, op.kw["substituir"]))
                                                            if op.kw.get("substituir") else ""), xalign=0,
                        ellipsize=Pango.EllipsizeMode.END)
        sub.add_css_class("caption")
        sub.add_css_class("dim-label")
        meio.append(sub)
        b.append(meio)
        b.append(pill("nova", "estado-nova"))
        rm = Gtk.Button(icon_name="edit-undo-symbolic", tooltip_text="Desfazer", valign=Gtk.Align.CENTER)
        rm.add_css_class("flat")
        rm.connect("clicked", lambda *_: self.pagina.remover_operacao(op))
        b.append(rm)
        row.set_child(b)
        return row

    def _bloco(self, p):
        v = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
        v.set_size_request(125, -1)
        h = Gtk.Box(spacing=6)
        h.append(Gtk.Image(icon_name=cx.TIPO_ICONE.get(p.tipo, "dialog-question-symbolic")))
        n = Gtk.Label(label=p.rotulo, xalign=0, ellipsize=Pango.EllipsizeMode.END, max_width_chars=16)
        n.add_css_class("xc-ponto")
        h.append(n)
        v.append(h)
        s = Gtk.Label(label=f"slot {p.slot} · {cx.TIPO_NOME.get(p.tipo, 'canal').lower()} {p.canal}", xalign=0,
                      ellipsize=Pango.EllipsizeMode.END)
        s.add_css_class("caption")
        s.add_css_class("dim-label")
        v.append(s)
        return v

    def _menu_xc(self, x):
        mb = Gtk.MenuButton(icon_name="view-more-symbolic", valign=Gtk.Align.CENTER)
        mb.add_css_class("flat")
        pop = Gtk.Popover()
        caixa = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, margin_top=6, margin_bottom=6,
                        margin_start=6, margin_end=6)

        def botao(rotulo, func, perigo=False):
            bt = Gtk.Button(label=rotulo)
            bt.add_css_class("flat")
            bt.get_child().set_xalign(0)
            if perigo:
                bt.get_child().add_css_class("error")
            bt.connect("clicked", lambda *_: (pop.popdown(), func()))
            caixa.append(bt)
        botao("Renomear…", lambda: self._renomear(x))
        if x.estado == 1:
            botao("Desativar", lambda: self._op("estado", f"Desativar conexão {x.indice} “{x.tag}”",
                                                 indice=x.indice, estado=0))
        elif x.estado == 0:
            botao("Ativar", lambda: self._op("estado", f"Ativar conexão {x.indice} “{x.tag}”",
                                              indice=x.indice, estado=5 if x.papel in (1, 2) else 1))
        res = [r for r in self.mapa.reserva_existente(x.destino) if r.indice != x.indice]
        if x.papel == 0 and x.estado == 1 and res:
            botao("Forçar failover para a reserva…", lambda: self._comando("utilCmdFailoverXc", x,
                  f"Forçar a troca da conexão {x.indice} “{x.tag}” para a reserva “{res[0].tag}”?"))
        if x.papel in (1, 2) and x.estado == 1:
            botao("Voltar para a principal (failback)…", lambda: self._comando("utilCmdFailbackXc", x,
                  f"Devolver o serviço da reserva “{x.tag}” para a conexão principal?"))
        botao("Apagar", lambda: self._op("apagar", f"Apagar conexão {x.indice} “{x.tag}” "
                                                    f"({self.mapa.ponto(x.origem).rotulo} → "
                                                    f"{self.mapa.ponto(x.destino).rotulo})", indice=x.indice), True)
        pop.set_child(caixa)
        mb.set_popover(pop)
        return mb

    # ------------------------------------------------------------ acoes
    def _op(self, tipo, desc, **kw):
        op = cx.Operacao(tipo, desc, **kw)
        op.origem = op.destino = None
        self.pagina.adicionar_operacao(op)

    def _renomear(self, x):
        d = Adw.AlertDialog(heading=f"Renomear conexão {x.indice}")
        e = Gtk.Entry(text=x.tag, max_length=31, activates_default=True)
        d.set_extra_child(e)
        d.add_response("cancelar", "Cancelar")
        d.add_response("ok", "Adicionar às alterações")
        d.set_response_appearance("ok", Adw.ResponseAppearance.SUGGESTED)
        d.set_default_response("ok")

        def resp(_d, r):
            if r == "ok" and e.get_text().strip() != x.tag:
                self._op("renomear", f"Renomear conexão {x.indice}: “{x.tag}” → “{e.get_text().strip()}”",
                         indice=x.indice, tag=e.get_text().strip())
        d.connect("response", resp)
        d.present(self.pagina.janela)
        GLib.idle_add(lambda: (e.grab_focus(), e.select_region(0, -1), False)[2])

    def _comando(self, nome, x, texto):
        d = Adw.AlertDialog(heading="Comando imediato", body=texto + "\n\nIsso é executado AGORA no equipamento "
                                                                     "em operação (não fica pendente).")
        d.add_response("cancelar", "Cancelar")
        d.add_response("ok", "Executar agora")
        d.set_response_appearance("ok", Adw.ResponseAppearance.DESTRUCTIVE)
        d.set_close_response("cancelar")

        def resp(_d, r):
            if r != "ok":
                return
            eq = self.pagina.eq

            def trabalho():
                cli = eq.cliente()
                try:
                    cx.comando(cli, self.mib, nome, x.indice)
                finally:
                    cli.close()

            def pronto(_r, err):
                no_main(self._comando_feito, err, x)
            self.nucleo.em_thread(trabalho, pronto)
        d.connect("response", resp)
        d.present(self.pagina.janela)

    def _comando_feito(self, err, x):
        if err:
            self.pagina.janela.toast(f"Equipamento recusou: {err}")
        else:
            self.pagina.janela.toast(f"Comando enviado para a conexão {x.indice}")
            self.nucleo.eventos.interno(self.pagina.eq.ip, self.pagina.eq.nome, "app.configuracao",
                                        f"Failover/failback manual da conexão {x.indice} por {self.nucleo.usuario}",
                                        0, "evento")
        self.recarregar()

    def _assistente(self, origem=None, destino=None):
        if not self.pagina.modo_edicao:
            self.pagina.janela.toast("Ligue o modo edição para criar conexões")
            return
        AssistenteConexao(self, origem, destino).present(self.pagina.janela)

    def _filtrar(self, chave):
        self.filtro = chave
        self.b_filtro.set_visible(chave is not None)
        self.redesenhar()

    # ------------------------------------------------------------ arrastar e soltar
    def _preparar(self, src, x, y, p):
        if not self.pagina.modo_edicao:
            self.pagina.janela.toast("Ligue o modo edição para criar conexões")
            return None
        self.arrastando = p.chave
        return Gdk.ContentProvider.new_for_value(GObject.Value(GObject.TYPE_STRING, p.chave))

    def _fim_arraste(self):
        self.arrastando = None

    def _entrar(self, alvo, x, y, row, p):
        if self.arrastando:
            erros, _ = self.verificar(self.arrastando, p.chave)
            row.add_css_class("drop-erro" if erros else "drop-ok")
            if erros:
                row.set_tooltip_text("\n".join(erros))
        return Gdk.DragAction.COPY

    def _sair(self, row):
        row.remove_css_class("drop-ok")
        row.remove_css_class("drop-erro")
        row.set_tooltip_text(getattr(row, "dica", None))

    def _soltar(self, alvo, valor, x, y, row, p):
        self._sair(row)
        origem = valor if isinstance(valor, str) else self.arrastando
        self.arrastando = None
        if not origem:
            return False
        erros, _ = self.verificar(origem, p.chave)
        if erros:
            self.pagina.janela.toast(erros[0])
            return False
        self._assistente(origem, p.chave)
        return True


def executar_operacoes(cli, mib, ops):
    """Executa as operacoes na ordem: apagar/estado/renomear antes de criar."""
    ordem = {"apagar": 0, "estado": 1, "renomear": 2, "criar": 3}
    ok, erros = [], []
    for op in sorted(ops, key=lambda o: ordem.get(o.tipo, 9)):
        try:
            ok.append((op, op.executar(cli, mib)))
        except snmp.SnmpError as e:
            erros.append(f"{op.descricao}: {e}")
    return ok, erros
