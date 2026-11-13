# -*- coding: utf-8 -*-
"""Regente — gerencia de NetVX / FlexiCoder para Linux (GTK4 + libadwaita)."""
import os
import sys

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk  # noqa: E402

from . import __version__, dados, importar, ui_backup  # noqa: E402
from .nucleo import Nucleo  # noqa: E402
from .ui_comum import CSS, dot, limpar, no_main, toolbar  # noqa: E402
from .ui_equipamento import PaginaEquipamento  # noqa: E402
from .ui_paginas import ListaEventos, Painel  # noqa: E402

APP_ID = "io.github.aragonxpd154.regente"
VERSAO = __version__


# ------------------------------------------------------------------ dialogos

class DialogoEquipamento(Adw.Dialog):
    def __init__(self, janela, eq=None):
        super().__init__(title="Editar equipamento" if eq else "Novo equipamento", content_width=520,
                         content_height=640)
        self.janela = janela
        self.eq = eq
        tv, hb = toolbar()
        hb.set_show_end_title_buttons(False)
        hb.set_show_start_title_buttons(False)
        c = Gtk.Button(label="Cancelar")
        c.connect("clicked", lambda *_: self.close())
        hb.pack_start(c)
        self.ok = Gtk.Button(label="Salvar")
        self.ok.add_css_class("suggested-action")
        self.ok.connect("clicked", self._salvar)
        hb.pack_end(self.ok)
        page = Adw.PreferencesPage()
        g1 = Adw.PreferencesGroup(title="Identificação")
        self.nome = Adw.EntryRow(title="Nome")
        self.ip = Adw.EntryRow(title="Endereço IP")
        self.local = Adw.EntryRow(title="Local / abrigo (opcional)")
        self.tipos = list(dados.TIPOS)
        self.tipo = Adw.ComboRow(title="Tipo", model=Gtk.StringList.new([dados.TIPOS[t] for t in self.tipos]))
        for w in (self.nome, self.ip, self.tipo, self.local):
            g1.add(w)
        page.add(g1)
        g2 = Adw.PreferencesGroup(title="SNMP")
        self.comm = Adw.PasswordEntryRow(title="Community de leitura")
        self.wcomm = Adw.PasswordEntryRow(title="Community de escrita (vazio = a mesma)")
        self.versao = Adw.ComboRow(title="Versão", model=Gtk.StringList.new(["SNMPv1 (padrão NetVX)", "SNMPv2c"]))
        self.timeout = Adw.SpinRow.new_with_range(10, 3000, 10)
        self.timeout.set_title("Timeout (centésimos de segundo)")
        self.retries = Adw.SpinRow.new_with_range(0, 10, 1)
        self.retries.set_title("Tentativas extras")
        self.intervalo = Adw.SpinRow.new_with_range(5, 3600, 5)
        self.intervalo.set_title("Intervalo de consulta (s)")
        self.porta = Adw.SpinRow.new_with_range(1, 65535, 1)
        self.porta.set_title("Porta SNMP")
        for w in (self.comm, self.wcomm, self.versao, self.porta, self.timeout, self.retries, self.intervalo):
            g2.add(w)
        page.add(g2)
        e = eq or dados.Equipamento(community="public", timeout_cs=100, retries=2, intervalo=30)
        self.nome.set_text(e.nome)
        self.ip.set_text(e.ip)
        self.local.set_text(e.local)
        self.tipo.set_selected(self.tipos.index(e.tipo) if e.tipo in self.tipos else 0)
        self.comm.set_text(e.community)
        self.wcomm.set_text(e.community_escrita)
        self.versao.set_selected(1 if e.versao in ("2", "2c") else 0)
        self.timeout.set_value(e.timeout_cs)
        self.retries.set_value(e.retries)
        self.intervalo.set_value(e.intervalo)
        self.porta.set_value(e.porta)
        self.erro = Gtk.Label(wrap=True, margin_bottom=12)
        self.erro.add_css_class("error")
        cx = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        page.set_vexpand(True)
        cx.append(page)
        cx.append(self.erro)
        tv.set_content(cx)
        self.set_child(tv)

    def _salvar(self, *_):
        import socket
        nome, ip = self.nome.get_text().strip(), self.ip.get_text().strip()
        if not nome or not ip:
            self.erro.set_text("Preencha nome e IP.")
            return
        try:
            socket.gethostbyname(ip)
        except OSError:
            self.erro.set_text("IP ou nome de host inválido.")
            return
        cad = self.janela.nucleo.cadastro
        porta = int(self.porta.get_value())
        outro = next((x for x in cad.itens if x.ip == ip and x.porta == porta), None)
        if outro and (not self.eq or outro.id != self.eq.id):
            self.erro.set_text(f"Já existe um equipamento com o IP {ip} ({outro.nome}).")
            return
        campos = dict(nome=nome, ip=ip, local=self.local.get_text().strip(),
                      tipo=self.tipos[self.tipo.get_selected()], community=self.comm.get_text(),
                      community_escrita=self.wcomm.get_text(),
                      versao="2c" if self.versao.get_selected() == 1 else "1",
                      timeout_cs=int(self.timeout.get_value()), retries=int(self.retries.get_value()),
                      intervalo=int(self.intervalo.get_value()), porta=porta)
        if self.eq:
            for k, v in campos.items():
                setattr(self.eq, k, v)
            cad.save()
            eq = self.eq
        else:
            eq = dados.Equipamento(**campos)
            cad.add(eq)
        self.close()
        self.janela.cadastro_mudou(eq)


class Preferencias(Adw.PreferencesDialog):
    def __init__(self, janela):
        super().__init__(title="Preferências")
        self.janela = janela
        nuc = janela.nucleo
        p = Adw.PreferencesPage(title="Geral", icon_name="preferences-system-symbolic")
        g = Adw.PreferencesGroup(title="Traps")
        porta = nuc.receptor.port if nuc.receptor and nuc.receptor.port else None
        st = Adw.ActionRow(title="Receptor de traps",
                           subtitle=f"Escutando em UDP/{porta}" if porta else
                           f"Inativo: {nuc.receptor.error if nuc.receptor else ''}")
        st.add_prefix(dot(bool(porta)))
        g.add(st)
        self.porta = Adw.SpinRow.new_with_range(0, 65535, 1)
        self.porta.set_title("Porta fixa (0 = 162, ou 10162 se a 162 estiver bloqueada)")
        self.porta.set_value(int(nuc.cfg["porta_traps"] or 0))
        self.porta.connect("notify::value", lambda w, _p: nuc.cfg.__setitem__("porta_traps", int(w.get_value())))
        g.add(self.porta)
        if porta and porta != 162:
            dica = Adw.ActionRow(title="Os equipamentos enviam traps para a porta 162",
                                 subtitle="Configure o Trap Destination do NetVX com a porta "
                                          f"{porta}, ou rode o instalador com --porta-162.")
            dica.add_prefix(Gtk.Image(icon_name="dialog-information-symbolic"))
            g.add(dica)
        p.add(g)
        ga = Adw.PreferencesGroup(title="Aparência")
        tema = Adw.ComboRow(title="Tema", model=Gtk.StringList.new(["Seguir o sistema", "Claro", "Escuro"]))
        tema.set_selected(["sistema", "claro", "escuro"].index(nuc.cfg["tema"] or "sistema"))

        def mudar_tema(w, _p):
            nuc.cfg["tema"] = ["sistema", "claro", "escuro"][w.get_selected()]
            aplicar_tema(nuc.cfg["tema"])
        tema.connect("notify::selected", mudar_tema)
        ga.add(tema)
        p.add(ga)
        g2 = Adw.PreferencesGroup(title="Notificações")
        sw = Adw.SwitchRow(title="Notificar alarmes na área de trabalho", active=bool(nuc.cfg["notificacoes"]))
        sw.connect("notify::active", lambda w, _p: nuc.cfg.__setitem__("notificacoes", w.get_active()))
        g2.add(sw)
        sev = Adw.ComboRow(title="A partir da severidade",
                           model=Gtk.StringList.new([dados.SEVERIDADES[i] for i in (1, 2, 3, 4)]))
        sev.set_selected(max(0, int(nuc.cfg["notificar_a_partir"]) - 1))
        sev.connect("notify::selected", lambda w, _p: nuc.cfg.__setitem__("notificar_a_partir", w.get_selected() + 1))
        g2.add(sev)
        p.add(g2)
        g3 = Adw.PreferencesGroup(title="Arquivos de referência",
                                  description="O Regente lê a MIB do NetVX e, se você tiver, o catálogo de "
                                              "traps do Vidiem EM. Importe pelo menu principal.")
        m = Adw.ActionRow(title="Pasta das MIBs", subtitle=nuc.cfg["mib_dir"])
        m.add_suffix(Gtk.Label(label=f"{len(nuc.mib.nodes)} objetos" if not nuc.mib_erro else nuc.mib_erro))
        g3.add(m)
        cat = Adw.ActionRow(title="Catálogo de traps (Trap.ini + ajuda)", subtitle=nuc.cfg["catalogo_dir"])
        cat.add_suffix(Gtk.Label(label=f"{len(nuc.catalogo.itens)} traps"))
        g3.add(cat)
        imp = Adw.ButtonRow(title="Importar dispositivos do Vidiem EM…") if hasattr(Adw, "ButtonRow") else None
        if imp:
            imp.connect("activated", lambda *_: janela.importar_em())
            g3.add(imp)
        p.add(g3)
        self.add(p)


# ------------------------------------------------------------------ janela

class Janela(Adw.ApplicationWindow):
    def __init__(self, app, nucleo):
        super().__init__(application=app, title="Regente", default_width=1360, default_height=860)
        self.nucleo = nucleo
        self.paginas_eq = {}
        self.backups = {}  # id -> (eq, parar)
        self.toasts = Adw.ToastOverlay()
        self.split = Adw.NavigationSplitView(min_sidebar_width=250, max_sidebar_width=320)
        self.toasts.set_child(self.split)
        self.set_content(self.toasts)
        # barra lateral
        hb = Adw.HeaderBar()
        hb.set_title_widget(Adw.WindowTitle(title="Regente", subtitle="NetVX · FlexiCoder"))
        add = Gtk.Button(icon_name="list-add-symbolic", tooltip_text="Novo equipamento")
        add.connect("clicked", lambda *_: DialogoEquipamento(self).present(self))
        hb.pack_start(add)
        menu = Gio.Menu()
        s1 = Gio.Menu()
        s1.append("Abrir backup .vr…", "win.abrir-vr")
        menu.append_section(None, s1)
        s2 = Gio.Menu()
        s2.append("Importar MIB do NetVX…", "win.importar-mib")
        s2.append("Importar catálogo de traps do Vidiem EM…", "win.importar-catalogo")
        s2.append("Importar dispositivos do Vidiem EM…", "win.importar")
        menu.append_section(None, s2)
        s3 = Gio.Menu()
        s3.append("Preferências", "win.preferencias")
        s3.append("Sobre o Regente", "win.sobre")
        menu.append_section(None, s3)
        hb.pack_end(Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu, primary=True))
        side = Adw.ToolbarView()
        side.add_top_bar(hb)
        self.lista = Gtk.ListBox()
        self.lista.add_css_class("navigation-sidebar")
        self.lista.connect("row-selected", self._nav)
        sc = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        sc.set_child(self.lista)
        side.set_content(sc)
        self.rodape = Gtk.Label(xalign=0, margin_start=12, margin_end=12, margin_top=6, margin_bottom=8, wrap=True)
        self.rodape.add_css_class("caption")
        self.rodape.add_css_class("dim-label")
        side.add_bottom_bar(self.rodape)
        self.split.set_sidebar(Adw.NavigationPage(title="Regente", child=side))
        self.painel = Painel(self)
        self.alarmes = ListaEventos(self, historico=False)
        self.historico = ListaEventos(self, historico=True)
        self.paginas = {"painel": Adw.NavigationPage(title="Painel", child=self.painel, tag="painel"),
                        "alarmes": Adw.NavigationPage(title="Alarmes", child=self.alarmes, tag="alarmes"),
                        "historico": Adw.NavigationPage(title="Histórico", child=self.historico, tag="historico")}
        self.split.set_content(self.paginas["painel"])
        for nome, cb in (("importar", lambda *_: self.importar_em()),
                         ("abrir-vr", lambda *_: ui_backup.escolher_e_abrir(self)),
                         ("importar-mib", lambda *_: self.importar_mib()),
                         ("importar-catalogo", lambda *_: self.importar_catalogo()),
                         ("preferencias", lambda *_: Preferencias(self).present(self)),
                         ("sobre", lambda *_: self._sobre()),
                         ("editar-eq", lambda *_: self._eq_atual() and DialogoEquipamento(self, self._eq_atual()).present(self)),
                         ("remover-eq", lambda *_: self._remover())):
            a = Gio.SimpleAction.new(nome, None)
            a.connect("activate", cb)
            self.add_action(a)
        app.set_accels_for_action("win.abrir-vr", ["<Ctrl>o"])
        self._montar_lista()
        self._rodape()
        nucleo.ouvintes.append(lambda ev, kw: no_main(self._evento, ev, kw))
        if not nucleo.tem_netvx:
            GLib.timeout_add(500, lambda: (self._pedir_mib(), False)[1])

    # -------------------------------------------------------------- navegacao
    def _montar_lista(self, selecionar=None):
        self.lista.disconnect_by_func(self._nav)
        limpar(self.lista)
        cont = self.nucleo.eventos.contagem()
        ativos = sum(sum(v.values()) for v in cont.values())
        for chave, rotulo, icone, extra in (("painel", "Painel", "view-grid-symbolic", ""),
                                            ("alarmes", "Alarmes ativos", "dialog-warning-symbolic",
                                             str(ativos) if ativos else ""),
                                            ("historico", "Histórico", "document-open-recent-symbolic", "")):
            self.lista.append(self._linha(chave, rotulo, Gtk.Image(icon_name=icone), extra))
        cab = Gtk.ListBoxRow(selectable=False, activatable=False)
        lb = Gtk.Label(label="EQUIPAMENTOS", xalign=0, margin_top=14, margin_start=6)
        lb.add_css_class("caption-heading")
        lb.add_css_class("dim-label")
        cab.set_child(lb)
        self.lista.append(cab)
        for e in self.nucleo.cadastro.itens:
            st = self.nucleo.estados.get(e.id)
            n = sum(cont.get(e.ip, {}).values())
            self.lista.append(self._linha("eq:" + e.id, e.nome, dot(st.online if st else None), str(n) if n else "",
                                          e.ip))
        if self.backups:
            cab = Gtk.ListBoxRow(selectable=False, activatable=False)
            lb = Gtk.Label(label="BACKUPS ABERTOS", xalign=0, margin_top=14, margin_start=6)
            lb.add_css_class("caption-heading")
            lb.add_css_class("dim-label")
            cab.set_child(lb)
            self.lista.append(cab)
            for eq, _p in self.backups.values():
                row = self._linha("eq:" + eq.id, eq.nome, Gtk.Image(icon_name="document-save-symbolic"), "",
                                  eq.backup.data_br)
                fx = Gtk.Button(icon_name="window-close-symbolic", valign=Gtk.Align.CENTER,
                                tooltip_text="Fechar backup")
                fx.add_css_class("flat")
                fx.add_css_class("circular")
                fx.connect("clicked", lambda _b, e=eq: self.fechar_backup(e))
                row.get_child().append(fx)
                self.lista.append(row)
        self.lista.connect("row-selected", self._nav)
        alvo = selecionar or getattr(self, "_atual", "painel")
        r = self.lista.get_first_child()
        while r:
            if getattr(r, "chave", None) == alvo:
                self.lista.select_row(r)
                break
            r = r.get_next_sibling()

    def _linha(self, chave, rotulo, prefixo, extra, sub=None):
        row = Gtk.ListBoxRow()
        row.chave = chave
        b = Gtk.Box(spacing=10, margin_top=4, margin_bottom=4)
        b.append(prefixo)
        tx = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True)
        tx.append(Gtk.Label(label=rotulo, xalign=0, ellipsize=3))
        if sub:
            s = Gtk.Label(label=sub, xalign=0)
            s.add_css_class("caption")
            s.add_css_class("dim-label")
            tx.append(s)
        b.append(tx)
        if extra:
            e = Gtk.Label(label=extra)
            e.add_css_class("sev-pill")
            e.add_css_class("sev-major")
            b.append(e)
        row.set_child(b)
        return row

    def _nav(self, _lb, row):
        if row is None or not hasattr(row, "chave"):
            return
        self._atual = row.chave
        if row.chave.startswith("eq:"):
            eq = self.nucleo.cadastro.por_id(row.chave[3:]) or self.backups.get(row.chave[3:], (None,))[0]
            if eq:
                self.abrir_equipamento(eq, da_lista=True)
            return
        pg = self.paginas[row.chave]
        pg.get_child().atualizar()
        self._mostrar(pg)

    def abrir_equipamento(self, eq, da_lista=False):
        pg = self.paginas_eq.get(eq.id)
        if pg is None:
            pg = Adw.NavigationPage(title=eq.nome, child=PaginaEquipamento(self, eq), tag="eq:" + eq.id)
            self.paginas_eq[eq.id] = pg
        self._mostrar(pg)
        if not da_lista:
            self._atual = "eq:" + eq.id
            self._montar_lista()
        return pg

    # -------------------------------------------------------------- backups .vr
    def abrir_backup(self, caminho):
        if not self.nucleo.tem_netvx:
            self._pedir_mib("Para abrir backups .vr o Regente precisa da MIB do NetVX.")
            return
        for eq, _p in self.backups.values():
            if eq.local == caminho:
                self.abrir_equipamento(eq)
                return
        self.toast(f"Abrindo {os.path.basename(caminho)}…")

        def pronto(res, err):
            def f():
                if err:
                    self.toast(f"Não foi possível abrir o backup: {err}")
                    return
                eq, b, parar = res
                self.backups[eq.id] = (eq, parar)
                self.nucleo.consultar_agora(eq)
                self.abrir_equipamento(eq)
                n = len(b.linhas) - len(b.mapeadas())
                self.toast(f"{b.dispositivo}: {len(b.mapeadas())} parâmetros" + (f", {n} fora da MIB" if n else ""))
            no_main(f)
        self.nucleo.em_thread(lambda: ui_backup.carregar(caminho, self.nucleo.mib), pronto)

    def fechar_backup(self, eq):
        item = self.backups.pop(eq.id, None)
        if not item:
            return
        item[1].set()
        self.paginas_eq.pop(eq.id, None)
        self.nucleo.estados.pop(eq.id, None)
        if getattr(self, "_atual", "") == "eq:" + eq.id:
            self._atual = "painel"
            self._mostrar(self.paginas["painel"])
        self._montar_lista()

    # -------------------------------------------------------------- arquivos de referencia
    def _pedir_mib(self, motivo=None):
        achado = importar.procurar_firmware()
        d = Adw.AlertDialog(heading="Falta a MIB do NetVX",
                            body=(motivo or "O Regente lê a MIB do NetVX para montar chassi, conexões, "
                                  "configuração e alarmes.") +
                                 " Ela vem no zip de firmware do NetVX (NetVx_Firmware_V8_x.zip) e não pode ser "
                                 "distribuída junto com o programa. Escolha o zip, a pasta ou o arquivo vr.mib." +
                                 (f"\n\nEncontrei: {achado}" if achado else ""))
        d.add_response("depois", "Agora não")
        if achado:
            d.add_response("achado", "Usar este")
            d.set_response_appearance("achado", Adw.ResponseAppearance.SUGGESTED)
        d.add_response("escolher", "Escolher…")
        if not achado:
            d.set_response_appearance("escolher", Adw.ResponseAppearance.SUGGESTED)
        d.set_close_response("depois")

        def resp(_d, r):
            if r == "achado":
                self._importar_mib_de(achado)
            elif r == "escolher":
                self.importar_mib()
        d.connect("response", resp)
        d.present(self)

    def importar_mib(self):
        f = Gtk.FileFilter(name="Firmware do NetVX ou MIB (*.zip, *.mib)")
        for p in ("*.zip", "*.ZIP", "*.mib", "*.MIB", "*.my"):
            f.add_pattern(p)
        lista = Gio.ListStore(item_type=Gtk.FileFilter)
        lista.append(f)
        dlg = Gtk.FileDialog(title="Zip do firmware do NetVX ou arquivo vr.mib", filters=lista, default_filter=f)

        def feito(d, res):
            try:
                arq = d.open_finish(res)
            except GLib.Error:
                return
            self._importar_mib_de(arq.get_path())
        dlg.open(self, None, feito)

    def _importar_mib_de(self, caminho):
        try:
            feitos = importar.importar_mib(caminho, self.nucleo.cfg["mib_dir"])
        except (importar.ErroImportacao, OSError) as e:
            self.toast(f"Erro: {e}")
            return
        self._recarregar_referencias()
        if self.nucleo.tem_netvx:
            self.toast(f"MIB importada ({', '.join(feitos)}): {len(self.nucleo.mib.nodes)} objetos")
        else:
            self.toast(self.nucleo.mib_erro or "O arquivo não parece ser a MIB do NetVX")

    def importar_catalogo(self):
        if os.path.isdir(importar.EM_WINE):
            try:
                importar.importar_catalogo(None, self.nucleo.cfg["catalogo_dir"])
                self._recarregar_referencias()
                self.toast(f"Catálogo importado do Vidiem EM (Wine): {len(self.nucleo.catalogo.itens)} traps")
                return
            except (importar.ErroImportacao, OSError):
                pass
        dlg = Gtk.FileDialog(title="Pacote do Vidiem EM (.tar.gz ou .zip)")

        def feito(d, res):
            try:
                arq = d.open_finish(res)
            except GLib.Error:
                return
            try:
                importar.importar_catalogo(arq.get_path(), self.nucleo.cfg["catalogo_dir"])
            except (importar.ErroImportacao, OSError, ValueError) as e:
                self.toast(f"Erro: {e}")
                return
            self._recarregar_referencias()
            self.toast(f"Catálogo de traps importado: {len(self.nucleo.catalogo.itens)} traps")
        dlg.open(self, None, feito)

    def _recarregar_referencias(self):
        self.nucleo.carregar_mib()
        self.nucleo.catalogo = dados.Catalogo(self.nucleo.mib, self.nucleo.cfg["catalogo_dir"])
        self.paginas_eq.clear()
        for e in self.nucleo.cadastro.itens:
            self.nucleo.consultar_agora(e)
        self._atual = "painel"
        self._mostrar(self.paginas["painel"])
        self._montar_lista()
        self.painel.atualizar()
        self._rodape()

    def _mostrar(self, pg):
        if self.split.get_content() is not pg:
            self.split.set_content(pg)
        self.split.set_show_content(True)

    def _eq_atual(self):
        a = getattr(self, "_atual", "")
        return self.nucleo.cadastro.por_id(a[3:]) if a.startswith("eq:") else None

    # -------------------------------------------------------------- eventos do nucleo
    def _evento(self, ev, kw):
        if ev == "estado":
            self._montar_lista()
            self.painel.atualizar()
            self._rodape()
        elif ev == "eventos":
            self.eventos_mudaram()
        elif ev == "trap":
            e = kw["ev"]
            if e["tipo"] == "raise":
                self.toast(f"{kw['equipamento']}: {e['mensagem'][:90]}")
        elif ev == "notificar":
            n = Gio.Notification.new(kw["titulo"])
            n.set_body(kw["texto"])
            n.set_priority(Gio.NotificationPriority.URGENT if kw.get("sev", 0) >= 4 else Gio.NotificationPriority.HIGH)
            self.get_application().send_notification(None, n)

    def eventos_mudaram(self):
        self._montar_lista()
        self.painel.atualizar()
        self.alarmes.atualizar()
        if self._atual == "historico":
            self.historico.atualizar()
        for pg in self.paginas_eq.values():
            pe = pg.get_child()
            if pe.stack.get_visible_child() is pe.alarmes:
                pe.alarmes.recarregar()

    def cadastro_mudou(self, eq):
        self.paginas_eq.pop(eq.id, None)
        self.nucleo.consultar_agora(eq)
        self._atual = "eq:" + eq.id
        self._montar_lista()
        self.painel.atualizar()

    def _remover(self):
        eq = self._eq_atual()
        if not eq:
            return
        d = Adw.AlertDialog(heading=f"Remover {eq.nome}?",
                            body="O histórico de eventos deste IP é mantido.")
        d.add_response("nao", "Cancelar")
        d.add_response("sim", "Remover")
        d.set_response_appearance("sim", Adw.ResponseAppearance.DESTRUCTIVE)

        def resp(_d, r):
            if r == "sim":
                self.nucleo.cadastro.remove(eq)
                self.paginas_eq.pop(eq.id, None)
                self._atual = "painel"
                self._montar_lista()
                self._mostrar(self.paginas["painel"])
                self.painel.atualizar()
        d.connect("response", resp)
        d.present(self)

    def importar_em(self):
        dlg = Gtk.FileDialog(title="Pasta Data (ou Data/Devices) do Vidiem EM")
        padrao = os.path.expanduser("~/.local/share/vidiem-em/prefix/drive_c/Program Files/Harris/Vidiem")
        if os.path.isdir(padrao):
            dlg.set_initial_folder(Gio.File.new_for_path(padrao))

        def feito(d, res):
            try:
                f = d.select_folder_finish(res)
            except GLib.Error:
                return
            try:
                n = self.nucleo.cadastro.importar_em(f.get_path())
            except OSError as e:
                self.toast(f"Erro: {e}")
                return
            self.toast(f"{n} equipamento(s) importado(s)" if n else "Nenhum equipamento novo encontrado")
            for e in self.nucleo.cadastro.itens:
                self.nucleo.consultar_agora(e)
            self._montar_lista()
            self.painel.atualizar()
        dlg.select_folder(self, None, feito)

    def _rodape(self):
        r = self.nucleo.receptor
        if r and r.port:
            self.rodape.set_text(f"Traps em UDP/{r.port}  ·  {len(self.nucleo.catalogo.itens)} tipos conhecidos")
        else:
            self.rodape.set_text("Receptor de traps inativo" + (f": {r.error}" if r and r.error else ""))

    def toast(self, msg):
        self.toasts.add_toast(Adw.Toast(title=GLib.markup_escape_text(msg), timeout=4))

    def _sobre(self):
        a = Adw.AboutDialog(application_name="Regente", version=VERSAO,
                            developer_name="Marcos Santos",
                            application_icon=APP_ID,
                            comments="Gerência de NetVX e FlexiCoder para Linux: chassi, cross-conexões por "
                                     "arrastar e soltar, alarmes por trap e backups .vr do Vidiem EM.",
                            website="https://github.com/aragonxpd154/regente",
                            issue_url="https://github.com/aragonxpd154/regente/issues",
                            license_type=Gtk.License.MIT_X11)
        a.add_legal_section("NetVX, FlexiCoder e Vidiem", None, Gtk.License.CUSTOM,
                            "NetVX, FlexiCoder e Vidiem são marcas de seus respectivos donos "
                            "(Harris / Imagine Communications). O Regente é um projeto independente, sem "
                            "relação com esses fabricantes, e não inclui a MIB, o catálogo de traps nem "
                            "outros arquivos deles: o usuário importa os arquivos que já possui.")
        a.present(self)


def aplicar_tema(t):
    esquema = {"claro": Adw.ColorScheme.FORCE_LIGHT, "escuro": Adw.ColorScheme.FORCE_DARK}.get(
        t, Adw.ColorScheme.DEFAULT)
    Adw.StyleManager.get_default().set_color_scheme(esquema)


class App(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_OPEN)
        self.nucleo = None
        self.pedir_backup = False

    def do_startup(self):
        Adw.Application.do_startup(self)
        prov = Gtk.CssProvider()
        prov.load_from_string(CSS) if hasattr(prov, "load_from_string") else prov.load_from_data(CSS.encode())
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), prov,
                                                  Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        dados.migrar_versao_antiga()
        self.nucleo = Nucleo()
        aplicar_tema(os.environ.get("REGENTE_TEMA") or self.nucleo.cfg["tema"])
        self.nucleo.iniciar()
        q = Gio.SimpleAction.new("sair", None)
        q.connect("activate", lambda *_: self.quit())
        self.add_action(q)
        self.set_accels_for_action("app.sair", ["<Ctrl>q"])

    def do_activate(self):
        w = self.props.active_window or Janela(self, self.nucleo)
        w.present()
        if self.pedir_backup:
            self.pedir_backup = False
            GLib.timeout_add(300, lambda: (ui_backup.escolher_e_abrir(w), False)[1])
        return w

    def do_open(self, arquivos, _n, _dica):
        w = self.do_activate()
        for f in arquivos:
            if f.get_path():
                GLib.timeout_add(700 if not self.nucleo.tem_netvx else 50,
                                 lambda c=f.get_path(): (w.abrir_backup(c), False)[1])

    def do_shutdown(self):
        if self.nucleo:
            self.nucleo.parar()
        Adw.Application.do_shutdown(self)


def main():
    if Adw.get_minor_version() < 5:
        print(f"O Regente precisa da libadwaita 1.5 ou mais nova (Zorin OS 18 / Ubuntu 24.04). "
              f"Encontrada: 1.{Adw.get_minor_version()}", file=sys.stderr)
        return 1
    app = App()
    argv = list(sys.argv)
    if "--abrir-backup" in argv:
        argv.remove("--abrir-backup")
        app.pedir_backup = True
    return app.run(argv)


if __name__ == "__main__":
    sys.exit(main())
