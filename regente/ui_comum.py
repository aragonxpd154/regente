# -*- coding: utf-8 -*-
"""Pecas de interface compartilhadas."""
import re
import time

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

from . import dados  # noqa: E402

CSS = """
.sev-pill { border-radius: 999px; padding: 1px 10px; font-weight: 700; font-size: 0.82em; }
.sev-critical { background: #c01c28; color: #fff; }
.sev-major    { background: #e66100; color: #fff; }
.sev-minor    { background: #f5c211; color: #3d3846; }
.sev-warning  { background: #62a0ea; color: #fff; }
.sev-info     { background: alpha(currentColor, 0.12); }
.sevbar { min-width: 5px; border-radius: 3px; margin: 6px 0; }
.sevbar.sev-info { background: alpha(currentColor, 0.15); }

.led { min-width: 12px; min-height: 12px; border-radius: 6px; background: alpha(currentColor, 0.15); }
.led-green { background: #2ec27e; box-shadow: 0 0 6px alpha(#2ec27e, 0.8); }
.led-amber { background: #f5c211; box-shadow: 0 0 6px alpha(#f5c211, 0.8); }
.led-red   { background: #e01b24; box-shadow: 0 0 6px alpha(#e01b24, 0.8); }
.led-off   { background: alpha(currentColor, 0.15); }

.status-dot { min-width: 10px; min-height: 10px; border-radius: 5px; }
.dot-online  { background: #2ec27e; }
.dot-offline { background: #e01b24; }
.dot-unknown { background: alpha(currentColor, 0.3); }

.eq-card { padding: 16px; border-radius: 14px; }
.eq-card.offline { box-shadow: inset 0 0 0 2px alpha(#e01b24, 0.7); }
.eq-card .nome { font-weight: 800; font-size: 1.15em; }
.big-number { font-size: 2.2em; font-weight: 800; }

.slot-card { padding: 10px 12px; border-radius: 12px; min-width: 150px; }
.slot-card.fault { box-shadow: inset 0 0 0 2px #e01b24; }
.slot-card.vazio { opacity: 0.45; }
.slot-num { font-weight: 800; font-size: 1.4em; opacity: 0.6; }

.chassi { padding: 14px 18px; border-radius: 14px;
          background: linear-gradient(135deg, #1c2a3a, #24384f); color: #e8eef5; }
.chassi .dim-label { color: alpha(#e8eef5, 0.7); }

.valor-alterado { color: @accent_color; font-weight: 700; }
.mono { font-family: monospace; }
columnview.data-table > listview > row > cell { padding: 4px 8px; }
"""

_TRAD = {
    "Sys": "Sistema", "Slot": "Slot", "Enc": "Encoder", "Dec": "Decoder", "Vid": "Vídeo", "Aud": "Áudio",
    "Mux": "Mux", "Atm": "ATM", "Ip": "IP", "Pgm": "Programa", "Ifc": "Interface", "Vc": "VC", "Gen": "Geral",
    "Alm": "Alarmes", "Trap": "Traps", "Ser": "Serial", "Gpo": "GPO", "Gpi": "GPI", "Xc": "Conexões",
    "Ctl": "Controle", "Rtr": "Roteamento", "Vbi": "VBI", "Vanc": "VANC", "Ttx": "Teletexto", "Isdb": "ISDB-T",
    "Ca": "Acesso condicional", "Scg": "SCG", "Ecm": "ECM", "Ecmg": "ECMG", "Emmg": "EMMG", "Eth": "Ethernet",
    "Lis": "Listener", "Dhcp": "DHCP", "Rte": "Rotas", "Aux": "Auxiliar", "Mph": "MPH", "Mphsvc": "Serviço MPH",
    "Scr": "Scrambler", "Desc": "Descritores", "Event": "Eventos", "Row": "Linhas", "New": "Novo",
    "Adv": "Avançado", "Lin": "Linhas", "Srv": "Serviço", "Mech": "Mecânica", "Ds3": "DS3", "E3": "E3",
    "Plcp": "PLCP", "Ss": "SONET/SDH", "Es": "ES", "Cmd": "Comandos", "Firmware": "Firmware",
    "Profile": "Perfis", "Cur": "Atuais", "Hist": "Histórico", "Rx": "Rx", "Tx": "Tx", "Dx": "Dx", "Mx": "Mx",
    "Ipp": "IPP", "Splice": "Splice", "Log": "Log", "System": "Sistema", "Cfg": "Configuração", "Dev": "Dispositivo",
}
ROOTS = {"cfg": "Configuração", "stat": "Status", "util": "Utilitários", "alm": "Alarmes", "dev": "Dispositivo"}


def tokens(name):
    return re.findall(r"[A-Z]?[a-z0-9]+|[A-Z]+(?=[A-Z]|$)", name)


def titulo_grupo(name):
    t = tokens(name)
    if t and t[0] in ROOTS:
        t = t[1:]
    return " › ".join(_TRAD.get(x, x) for x in t) or name


def titulo_campo(name, prefixo):
    """'cfgSlotEncVidBitRate' com prefixo 'cfgSlotEncVid' -> 'Bit Rate'."""
    resto = name[len(prefixo):] if prefixo and name.startswith(prefixo) else name
    t = tokens(resto) or tokens(name)
    if len(t) > 1 and t[0] in ROOTS:
        t = t[1:]
    return " ".join(t) if t else name


def quando(ts):
    if not ts:
        return ""
    lt = time.localtime(ts)
    if time.strftime("%Y%m%d", lt) == time.strftime("%Y%m%d"):
        return time.strftime("hoje %H:%M:%S", lt)
    return time.strftime("%d/%m/%Y %H:%M:%S", lt)


def uptime_txt(ticks):
    if ticks is None:
        return "—"
    s = int(ticks) // 100
    d, s = divmod(s, 86400)
    h, s = divmod(s, 3600)
    m, _ = divmod(s, 60)
    return (f"{d} d " if d else "") + f"{h} h {m:02d} min"


def led(cor):
    """cor: valor de VrLedColor (0 none,1 off,2 green,3 amber,4 red) ou texto."""
    w = Gtk.Box()
    w.add_css_class("led")
    nome = {2: "green", 3: "amber", 4: "red"}.get(cor, cor if isinstance(cor, str) else "off")
    w.add_css_class(f"led-{nome}")
    w.set_valign(Gtk.Align.CENTER)
    return w


def pill_sev(sev):
    lb = Gtk.Label(label=dados.SEVERIDADES.get(sev, "?"))
    lb.add_css_class("sev-pill")
    lb.add_css_class(dados.SEV_CSS.get(sev, "sev-info"))
    lb.set_valign(Gtk.Align.CENTER)
    return lb


def dot(online):
    w = Gtk.Box()
    w.add_css_class("status-dot")
    w.add_css_class("dot-online" if online else "dot-unknown" if online is None else "dot-offline")
    w.set_valign(Gtk.Align.CENTER)
    return w


def limpar(box):
    c = box.get_first_child()
    while c:
        n = c.get_next_sibling()
        box.remove(c)
        c = n


def no_main(func, *args):
    GLib.idle_add(lambda: (func(*args), False)[1])


def toolbar(titulo=None, subtitulo=None, conteudo=None, header=None):
    tv = Adw.ToolbarView()
    hb = header or Adw.HeaderBar()
    if titulo is not None and header is None:
        hb.set_title_widget(Adw.WindowTitle(title=titulo, subtitle=subtitulo or ""))
    tv.add_top_bar(hb)
    if conteudo is not None:
        tv.set_content(conteudo)
    return tv, hb


def status_page(icone, titulo, desc=""):
    sp = Adw.StatusPage(icon_name=icone, title=titulo, description=desc)
    sp.set_vexpand(True)
    return sp
