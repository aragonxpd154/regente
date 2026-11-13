# -*- coding: utf-8 -*-
"""Nucleo do app: MIB, catalogo, cadastro, eventos, receptor de traps e polling."""
import getpass
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from . import dados, snmp
from .smi import Mib, find_mibs

SYS_UPTIME = (1, 3, 6, 1, 2, 1, 1, 3, 0)
SYS_NAME = (1, 3, 6, 1, 2, 1, 1, 5, 0)
SYS_DESCR = (1, 3, 6, 1, 2, 1, 1, 1, 0)
LEDS = ("statSysGenLedSystem", "statSysGenLedModule", "statSysGenLedInput", "statSysGenLedAlarm")
INFO = ("statSysGenVersion", "statSysGenChassisName", "statSysGenSerNum", "statSysGenFwTitle", "statSysGenModel")


class Estado:
    def __init__(self):
        self.online = None
        self.uptime = None
        self.leds = {}
        self.info = {}
        self.erro = ""
        self.ultimo = 0
        self.falhas = 0
        self.alarmes_eq = None   # alarmes ativos na tabela almCur do proprio equipamento


class Nucleo:
    def __init__(self):
        self.cfg = dados.Config()
        self.cadastro = dados.Cadastro()
        self.eventos = dados.Eventos()
        self.mib = None
        self.mib_erro = ""
        self.carregar_mib()
        self.catalogo = dados.Catalogo(self.mib, self.cfg["catalogo_dir"])
        self.estados = {}
        self.ouvintes = []          # funcoes(evento:str, dados:dict)
        self.receptor = None
        self.pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="snmp")
        self._parar = threading.Event()
        self._prox = {}
        self.usuario = getpass.getuser()

    # ------------------------------------------------------------ recursos
    def carregar_mib(self):
        arqs = find_mibs(self.cfg["mib_dir"])
        if not arqs:
            self.mib = Mib()
            self.mib._resolve()
            self.mib_erro = f"Nenhuma MIB em {self.cfg['mib_dir']}"
            return
        try:
            self.mib = Mib.load_files(arqs)
            self.mib_erro = ""
        except Exception as e:  # MIB com erro nao pode derrubar o app
            self.mib = Mib()
            self.mib._resolve()
            self.mib_erro = f"Erro lendo a MIB: {e}"

    @property
    def tem_netvx(self):
        return self.mib.get("statSysGenVersion") is not None

    def avisar(self, evento, **kw):
        for f in list(self.ouvintes):
            try:
                f(evento, kw)
            except Exception as e:
                print("ouvinte falhou:", e)

    # ------------------------------------------------------------ ciclo
    def iniciar(self):
        porta = int(self.cfg["porta_traps"] or 0) or None
        self.receptor = snmp.TrapReceiver(self._trap, porta)
        if self.receptor.open():
            self.receptor.start()
        threading.Thread(target=self._agendador, daemon=True, name="agendador").start()

    def parar(self):
        self._parar.set()
        if self.receptor:
            self.receptor.stop()
        self.pool.shutdown(wait=False, cancel_futures=True)

    def _agendador(self):
        while not self._parar.is_set():
            agora = time.time()
            for eq in list(self.cadastro.itens):
                if self._prox.get(eq.id, 0) <= agora:
                    self._prox[eq.id] = agora + max(5, eq.intervalo)
                    self.pool.submit(self.consultar, eq)
            self._parar.wait(1.0)

    def consultar_agora(self, eq):
        self._prox[eq.id] = time.time() + max(5, eq.intervalo)
        self.pool.submit(self.consultar, eq)

    def consultar(self, eq):
        st = self.estados.setdefault(eq.id, Estado())
        cli = eq.cliente()
        estava = st.online
        try:
            oids = [SYS_UPTIME]
            leds = [self.mib.get(n) for n in LEDS] if eq.tipo == "vr" and self.tem_netvx else []
            leds = [n for n in leds if n]
            try:
                vbs = cli.get(oids + [n.oid + (0,) for n in leds])
            except snmp.SnmpPduError:
                vbs = cli.get(oids)  # nao e NetVX (ou MIB diferente)
                leds = []
            st.uptime = vbs[0][2]
            st.leds = {n.name: vbs[i + 1][2] for i, n in enumerate(leds) if vbs[i + 1][1] == snmp.INT}
            if not st.info or estava is not True:
                st.info = self._ler_info(cli, eq)
            col = self.mib.get("almCurDesc") if eq.tipo == "vr" else None
            if col and leds:
                try:
                    st.alarmes_eq = sum(1 for _ in cli.walk(col.oid, limit=500))
                except snmp.SnmpError:
                    st.alarmes_eq = None
            st.online, st.erro, st.falhas = True, "", 0
        except snmp.SnmpError as e:
            st.falhas += 1
            st.online, st.erro = False, str(e)
        except OSError as e:
            st.falhas += 1
            st.online, st.erro = False, f"erro de rede: {e}"
        finally:
            cli.close()
        st.ultimo = time.time()
        com = "app.comunicacao"
        if st.online and (estava is False or (estava is None and self.eventos.tem_ativo(eq.ip, com))):
            self.eventos.interno(eq.ip, eq.nome, com, f"Comunicação restabelecida com {eq.nome}", 0, "clear")
            self.avisar("eventos")
        elif st.online is False and estava is not False and not self.eventos.tem_ativo(eq.ip, com):
            self.eventos.interno(eq.ip, eq.nome, com, f"Sem comunicação com {eq.nome}: {st.erro}", 3, "raise")
            if estava is True:
                self.avisar("notificar", titulo=f"{eq.nome} sem comunicação", texto=st.erro, sev=3)
            self.avisar("eventos")
        self.avisar("estado", eq=eq)

    def _ler_info(self, cli, eq):
        info = {}
        try:
            info["sysDescr"] = self.mib.format_value(None, *cli.get_one(SYS_DESCR)[1:])
        except snmp.SnmpError:
            pass
        if eq.tipo == "vr" and self.tem_netvx:
            for n in INFO:
                nd = self.mib.get(n)
                if not nd:
                    continue
                try:
                    o, t, v = cli.get_one(nd.oid + (0,))
                    info[n] = self.mib.format_value(nd, t, v)
                except snmp.SnmpError:
                    pass
        return info

    # ------------------------------------------------------------ traps
    def _trap(self, trap):
        ev = self.catalogo.interpretar(trap)
        eq = self.cadastro.por_ip(trap["source"])
        nome = eq.nome if eq else trap["source"]
        novo, limpos = self.eventos.registrar(ev, nome, self.catalogo)
        self.avisar("trap", ev=ev, id=novo, limpos=limpos, equipamento=nome)
        self.avisar("eventos")
        if ev["tipo"] == "raise" and ev["severidade"] >= int(self.cfg["notificar_a_partir"]) and self.cfg["notificacoes"]:
            self.avisar("notificar", titulo=f"{dados.SEVERIDADES[ev['severidade']]}: {nome}",
                        texto=ev["mensagem"], sev=ev["severidade"])

    # ------------------------------------------------------------ utilitarios para a interface
    def em_thread(self, func, pronto, *args):
        """Roda func(*args) no pool; chama pronto(resultado, erro) depois (na thread do pool)."""
        def run():
            try:
                r = func(*args)
            except Exception as e:  # noqa
                pronto(None, e)
                return
            pronto(r, None)
        return self.pool.submit(run)
