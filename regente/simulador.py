# -*- coding: utf-8 -*-
"""Simulador de NetVX construido a partir da vr.mib.

Responde GET/GETNEXT/GETBULK/SET (v1 e v2c) com valores plausiveis, tem um
chassi com modulos, alarmes ativos, e pode disparar traps raise/clear.

  regente simulador --mib-dir PASTA [--porta 1161]
         [--traps-para 127.0.0.1:10162] [--intervalo 8] [--nome NetVX-SIM]
"""
import argparse
import bisect
import random
import socket
import threading
import time

from . import snmp
from .smi import Mib, find_mibs

SLOTS = {  # slot -> (tipo VrModuleType, nome, status)
    1: (4, "ENC-S11", 3), 2: (10, "ENC-H11", 3), 3: (3, "DEC-S11", 3), 4: (3, "DEC-S11", 2),
    5: (9, "TMX-S12", 3), 9: (1, "ATM-M11", 3), 17: (5, "SYS-G10", 3),
}
# familias de tabela -> {slot: [indices de VC/canal]}
MUX_DX, MUX_MX = [1, 2, 3], [11, 12, 13]
FAMILIAS = {"SlotEnc": {1: [1], 2: [1]}, "SlotDec": {3: [1], 4: [1]}, "SlotAtm": {9: [1, 2, 3, 4]},
            "SlotMux": {5: MUX_DX + MUX_MX}, "SlotIp": {}, "SlotScr": {}}
ENCS = {(1, 1): ("Canal 1 SD", "CANAL 1 SD"), (2, 1): ("Canal 1 HD", "CANAL 1 HD")}
DECS = {(3, 1): ("DEC Rádio", 1), (4, 1): ("DEC Retorno Rede", 2)}
ATM_VCS = {(9, 1): ("Enlace TX SD", 8000000, 0), (9, 2): ("Enlace RX Rede", 0, 15000000),
           (9, 3): ("Enlace TX HD", 20000000, 0), (9, 4): ("Reserva RX Rede", 0, 15000000)}
MUX_VCS = {(5, 1): ("ISDB-T prog 1", 0), (5, 2): ("ISDB-T prog 2", 0), (5, 3): ("EPG", 2),
           (5, 11): ("MUX HD", 0), (5, 12): ("MUX SD", 0), (5, 13): ("MUX 1seg", 0)}
# (sslot, schan, dslot, dchan, tag, estado, papel)
XCS_INICIAIS = [(1, 1, 9, 1, "SD p/ enlace", 1, 0), (9, 2, 3, 1, "Rede p/ DEC Rádio", 1, 0),
                (2, 1, 5, 11, "HD p/ MUX", 1, 0), (5, 1, 4, 1, "ISDB p/ DEC Retorno", 1, 0),
                (9, 4, 3, 1, "Reserva p/ DEC Rádio", 5, 1)]
XC_TODAS = ("cfgSysXcNext", "cfgSysXcTag", "cfgSysXcSSlot", "cfgSysXcSChan", "cfgSysXcDSlot",
            "cfgSysXcDChan", "cfgSysXcRowState", "cfgSysXcRole")
TAGS = {1: "ENC SD Canal 1", 2: "ENC HD Canal 1", 3: "DEC Rádio", 4: "DEC Retorno", 5: "MUX ISDB-T",
        9: "ATM Enlace", 17: "Controladora"}


class Agent:
    def __init__(self, mib, name="NetVX-SIM", community="public", wcommunity="private"):
        self.mib = mib
        self.name = name
        self.ro, self.rw = community.encode(), wcommunity.encode()
        self.data = {}  # oid -> (tag, valor, node)
        self.lock = threading.Lock()
        self.start = time.time()
        self.seq = 100
        self.alarms = {}  # seq -> (tipo, slot, desc, raise_trap_oid)
        self._build()

    # ------------------------------------------------------------ dados
    def _value_for(self, nd, idx):
        n = nd.name
        if nd.enums:
            keys = sorted(nd.enums)
            nz = [k for k in keys if k != 0]
            return snmp.INT, (nz[0] if nz else keys[0])
        b = nd.base
        if b == "string":
            low = n.lower()
            if "version" in low or "fwident" in low:
                return snmp.OCTETS, b"8.4.7"
            if "sernum" in low:
                return snmp.OCTETS, ("SN%06d" % (4100 + sum(idx))).encode()
            if "name" in low or "tag" in low:
                return snmp.OCTETS, (self.name if not idx else f"{n[-12:]}-{'.'.join(map(str, idx))}").encode()
            if "date" in low:
                return snmp.OCTETS, time.strftime("%Y-%m-%d").encode()
            if "time" in low:
                return snmp.OCTETS, time.strftime("%H:%M:%S").encode()
            return snmp.OCTETS, b""
        if b == "octets" or b == "bits":
            return snmp.OCTETS, b""
        if b == "mac":
            return snmp.OCTETS, bytes([0, 0x0c, 0x4a, 0x10, 0x20, sum(idx) & 0xff])
        if b == "ip":
            return snmp.IPADDR, bytes([10, 1, 1, 20 + (idx[0] if idx else 0)])
        if b == "oid":
            return snmp.OID, (0, 0)
        if b in ("counter", "counter64"):
            return snmp.COUNTER32, random.randint(0, 1000)
        if b == "timeticks":
            return snmp.TIMETICKS, 0
        if b == "uint":
            if nd.defval and nd.defval.isdigit():
                return snmp.GAUGE32, int(nd.defval)
            return snmp.GAUGE32, (nd.range[0][0] if nd.range else 0)
        # int
        if nd.defval:
            try:
                return snmp.INT, int(nd.defval)
            except ValueError:
                pass
        return snmp.INT, (nd.range[0][0] if nd.range else 0)

    def _index_values(self, row):
        cols = self.mib.index_columns(row)
        if not cols:
            return []
        nome = row.name
        fam = next((f for f in FAMILIAS if nome.startswith(("cfg" + f, "stat" + f))), None)
        combos = [()]
        for n, c in enumerate(cols):
            if "Slot" in c.name and c.tc == "VrSlotIndex":
                vals = sorted(FAMILIAS[fam]) if fam else sorted(SLOTS)
            elif c.base in ("int", "uint"):
                if fam and n == 1:
                    vals = None  # depende do slot
                else:
                    vals = [1, 2] if len(cols) > 1 else [1, 2, 3]
            else:
                return []
            if vals is None:
                novo = []
                for x in combos:
                    lista = FAMILIAS[fam].get(x[0], [1])
                    if "MuxDx" in nome:
                        lista = MUX_DX
                    elif "MuxMx" in nome:
                        lista = MUX_MX
                    elif "Vc" not in nome:
                        lista = [1]
                    novo += [x + (v,) for v in lista]
                combos = novo
            else:
                combos = [x + (v,) for x in combos for v in vals]
        return combos[:60]

    def _build(self):
        m = self.mib
        for nd in m.nodes.values():
            if nd.kind == "scalar" and nd.readable:
                t, v = self._value_for(nd, ())
                self.data[nd.oid + (0,)] = [t, v, nd]
        for nd in m.nodes.values():
            if nd.kind != "table" or not nd.children:
                continue
            row = m.nodes[nd.children[0]]
            if row.name in ("almCurEntry", "almHistEntry", "cfgSysXcEntry"):
                continue
            for idx in self._index_values(row):
                for cname in row.children:
                    c = m.nodes[cname]
                    if not c.readable:
                        continue
                    t, v = self._value_for(c, idx)
                    self.data[c.oid + idx] = [t, v, c]
        # chassi realista
        g = m.get
        for slot, (typ, nome, st) in SLOTS.items():
            for col, val in (("statSlotGenType", (snmp.INT, typ)), ("statSlotGenModel", (snmp.INT, typ)),
                             ("statSlotGenStatus", (snmp.INT, st)),
                             ("statSlotGenTypeName", (snmp.OCTETS, nome.encode())),
                             ("statSlotGenFault", (snmp.OCTETS, b"Falha de hardware DSP" if st == 2 else b"")),
                             ("statSlotGenLed1", (snmp.INT, 4 if st == 2 else 2)),
                             ("statSlotGenLed2", (snmp.INT, 2)), ("statSlotGenLed3", (snmp.INT, 1)),
                             ("statSlotGenLed4", (snmp.INT, 1)), ("statSlotGenLed5", (snmp.INT, 1)),
                             ("statSlotGenSerNum", (snmp.OCTETS, ("HV%07d" % (5200 + slot)).encode())),
                             ("statSlotGenVersion", (snmp.OCTETS, b"8.4.7"))):
                nd = g(col)
                if nd:
                    self.data[nd.oid + (slot,)] = [val[0], val[1], nd]
        for col, val in (("statSysGenLedSystem", 2), ("statSysGenLedModule", 4), ("statSysGenLedInput", 2),
                         ("statSysGenLedAlarm", 3)):
            nd = g(col)
            if nd:
                self.data[nd.oid + (0,)] = [snmp.INT, val, nd]
        for col, val in (("statSysGenChassisName", self.name), ("statSysGenFwTitle", "Harris NetVX (TM) | VideoRunner"),
                         ("statSysGenSerNum", "NVX0042517"), ("statSysGenVersion", "8.4.7")):
            nd = g(col)
            if nd:
                self.data[nd.oid + (0,)] = [snmp.OCTETS, val.encode(), nd]
        self._pontos()
        for i, (ss, sc, ds, dc, tag, est, papel) in enumerate(XCS_INICIAIS, 1):
            self._xc_criar(i)
            self._xc_set(i, ss, sc, ds, dc, tag, est, papel)
        self._set("devGenXcMax", (), snmp.INT, 1024)
        self._xc_hint()
        self.raise_alarm(16, 4, 0, "Perda de vídeo na entrada SDI", "trapTypeVidLossRaise", send=None)
        self.raise_alarm(2, 2, 1, "Perda de áudio no par 1", "trapTypeAudLossRaise", send=None)
        self._sort()

    def _sort(self):
        self.keys = sorted(self.data)

    # ------------------------------------------------------------ pontos e cross-conexoes
    def _set(self, nome, idx, tag, val):
        nd = self.mib.get(nome)
        if nd:
            self.data[nd.oid + (idx if idx else (0,))] = [tag, val, nd]

    def _pontos(self):
        for (sl, ch), (tag, nome) in ENCS.items():
            self._set("cfgSlotEncPgmTag", (sl, ch), snmp.OCTETS, tag.encode())
            self._set("cfgSlotEncPgmName", (sl, ch), snmp.OCTETS, nome.encode())
        for (sl, ch), (tag, prog) in DECS.items():
            self._set("cfgSlotDecPgmTag", (sl, ch), snmp.OCTETS, tag.encode())
            self._set("cfgSlotDecPgmProgNum", (sl, ch), snmp.INT, prog)
        for (sl, ch), (tag, tx, rx) in ATM_VCS.items():
            self._set("cfgSlotAtmVcTag", (sl, ch), snmp.OCTETS, tag.encode())
            self._set("cfgSlotAtmVcFunction", (sl, ch), snmp.INT, 1)
            self._set("cfgSlotAtmVcTxRate", (sl, ch), snmp.GAUGE32, tx)
            self._set("cfgSlotAtmVcRxRate", (sl, ch), snmp.GAUGE32, rx)
            self._set("cfgSlotAtmVcRowState", (sl, ch), snmp.INT, 1)
        for (sl, ch), (tag, fn) in MUX_VCS.items():
            pre = "cfgSlotMuxDxVc" if ch in MUX_DX else "cfgSlotMuxMxVc"
            self._set(pre + "Tag", (sl, ch), snmp.OCTETS, tag.encode())
            self._set(pre + "Function", (sl, ch), snmp.INT, fn)
            self._set(pre + "RowState", (sl, ch), snmp.INT, 1)

    def _xc_oid(self, col, i):
        return self.mib.get(col).oid + (i,)

    def _xc_existe(self, i):
        return self._xc_oid("cfgSysXcRowState", i) in self.data

    def _xc_criar(self, i):
        for col, tag, val in (("cfgSysXcNext", snmp.INT, 0), ("cfgSysXcTag", snmp.OCTETS, b""),
                              ("cfgSysXcSSlot", snmp.INT, 0), ("cfgSysXcSChan", snmp.INT, 0),
                              ("cfgSysXcDSlot", snmp.INT, 0), ("cfgSysXcDChan", snmp.INT, 0),
                              ("cfgSysXcRowState", snmp.INT, 0), ("cfgSysXcRole", snmp.INT, 0)):
            self._set(col, (i,), tag, val)

    def _xc_set(self, i, ss, sc, ds, dc, tag, est, papel):
        for col, val in (("cfgSysXcSSlot", ss), ("cfgSysXcSChan", sc), ("cfgSysXcDSlot", ds),
                         ("cfgSysXcDChan", dc), ("cfgSysXcRowState", est), ("cfgSysXcRole", papel)):
            self.data[self._xc_oid(col, i)][1] = val
        self.data[self._xc_oid("cfgSysXcTag", i)][1] = tag.encode()

    def _xc_hint(self):
        livre = next((i for i in range(1, 1025) if not self._xc_existe(i)), 0)
        self._set("cfgSysXcHint", (), snmp.INT, livre)

    def _xc_val(self, col, i):
        return self.data[self._xc_oid(col, i)][1]

    def _xc_setar(self, nd, i, val, v1):
        """Regras do NetVX para a cfgSysXcTable. Devolve codigo de erro SNMP (0 = ok)."""
        erro_estado = 3 if v1 else 12
        if nd.name == "cfgSysXcRowState":
            if val == 2:
                if self._xc_existe(i):
                    return erro_estado
                self._xc_criar(i)
                print(f"[sim] XC {i} criada (inativa)", flush=True)
            elif val == 3:
                if self._xc_existe(i):
                    for k in [k for k in self.data if k[:-1] in {self.mib.get(c).oid for c in XC_TODAS} and k[-1] == i]:
                        del self.data[k]
                print(f"[sim] XC {i} apagada", flush=True)
            elif val in (0, 1, 5):
                if not self._xc_existe(i):
                    return 2 if v1 else 11
                if val in (1, 5) and not all(self._xc_val(c, i) for c in
                                             ("cfgSysXcSSlot", "cfgSysXcSChan", "cfgSysXcDSlot", "cfgSysXcDChan")):
                    return erro_estado
                self.data[self._xc_oid("cfgSysXcRowState", i)][1] = val
                print(f"[sim] XC {i} -> estado {val}", flush=True)
            else:
                return 3 if v1 else 10
            self._xc_hint()
            self._sort()
            return 0
        if not self._xc_existe(i):
            return 2 if v1 else 11
        if nd.name in ("cfgSysXcSSlot", "cfgSysXcSChan", "cfgSysXcDSlot", "cfgSysXcDChan") and \
                self._xc_val("cfgSysXcRowState", i) in (1, 5):
            return erro_estado  # nao pode mudar origem/destino com a conexao ativa
        self.data[self._xc_oid(nd.name, i)][1] = val
        return 0

    def _failover(self, nome, i):
        if not self._xc_existe(i):
            return
        dst = (self._xc_val("cfgSysXcDSlot", i), self._xc_val("cfgSysXcDChan", i))
        pares = [j for j in range(1, 1025) if j != i and self._xc_existe(j) and
                 (self._xc_val("cfgSysXcDSlot", j), self._xc_val("cfgSysXcDChan", j)) == dst]
        if nome == "utilCmdFailoverXc":
            res = [j for j in pares if self._xc_val("cfgSysXcRowState", j) == 5]
            if res:
                self.data[self._xc_oid("cfgSysXcRowState", i)][1] = 0
                self.data[self._xc_oid("cfgSysXcRowState", res[0])][1] = 1
                print(f"[sim] failover XC {i} -> {res[0]}", flush=True)
        else:
            prim = [j for j in pares if self._xc_val("cfgSysXcRole", j) == 0]
            if prim:
                self.data[self._xc_oid("cfgSysXcRowState", prim[0])][1] = 1
                self.data[self._xc_oid("cfgSysXcRowState", i)][1] = 5
                print(f"[sim] failback XC {i} -> {prim[0]}", flush=True)

    # ------------------------------------------------------------ alarmes
    def raise_alarm(self, atype, slot, sub, desc, trapname, send):
        self.seq += 1
        seq = self.seq
        self.alarms[seq] = (atype, slot, sub, desc, trapname)
        self._sync_almcur()
        if send:
            self.trap(send, trapname, seq, slot, sub, desc)
        return seq

    def clear_alarm(self, seq, send):
        a = self.alarms.pop(seq, None)
        if not a:
            return
        self._sync_almcur()
        if send:
            self.seq += 1
            clr = a[4].replace("Raise", "Clear")
            nd = self.mib.get(clr)
            if nd:
                vb = self._vars(nd, self.seq, a[1], a[2], a[3], raise_seq=seq)
                snmp.send_trap(send[0], send[1], self.ro, nd.oid, vb, uptime=self.uptime(), origem=getattr(self, "ip", None))

    def _sync_almcur(self):
        m = self.mib
        cols = {c: m.get(c) for c in ("almCurLoc1", "almCurLoc2", "almCurLoc3", "almCurType",
                                       "almCurSubtype", "almCurDesc", "almCurTag")}
        for k in [k for k, v in self.data.items() if v[2] is not None and v[2].name in cols]:
            del self.data[k]
        for seq, (atype, slot, sub, desc, _) in self.alarms.items():
            idx = (slot, max(sub, 0) or 1, 1, atype, seq)
            vals = {"almCurLoc1": (snmp.INT, slot), "almCurLoc2": (snmp.INT, max(sub, 0) or 1),
                    "almCurLoc3": (snmp.INT, 1), "almCurType": (snmp.INT, atype), "almCurSubtype": (snmp.INT, seq),
                    "almCurDesc": (snmp.OCTETS, desc.encode()), "almCurTag": (snmp.OCTETS, TAGS.get(slot, "").encode())}
            for c, nd in cols.items():
                if nd and nd.readable:
                    self.data[nd.oid + idx] = [vals[c][0], vals[c][1], nd]
        self._sort()

    def _vars(self, nd, seq, slot, sub, desc, raise_seq=None):
        out = []
        for name in nd.objects:
            v = self.mib.get(name)
            if not v:
                continue
            o = v.oid + (0,)
            if name == "trapVarSeq":
                out.append((o, snmp.INT, seq))
            elif name == "trapVarRaiseSeq":
                out.append((o, snmp.INT, raise_seq or 0))
            elif name == "trapVarLoc1":
                out.append((o, snmp.INT, slot))
            elif name == "trapVarLoc2":
                out.append((o, snmp.INT, max(sub, 0) or 1))
            elif name == "trapVarLoc3":
                out.append((o, snmp.INT, 1))
            elif name == "trapVarTag":
                out.append((o, snmp.OCTETS, TAGS.get(slot, "").encode()))
            elif name == "trapVarDesc":
                out.append((o, snmp.OCTETS, desc.encode()))
            else:
                out.append((o, snmp.INT, 0))
        return out

    def trap(self, dest, trapname, seq, slot, sub, desc):
        nd = self.mib.get(trapname)
        if nd:
            snmp.send_trap(dest[0], dest[1], self.ro, nd.oid, self._vars(nd, seq, slot, sub, desc), uptime=self.uptime(), origem=getattr(self, "ip", None))

    def uptime(self):
        return int((time.time() - self.start) * 100)

    # ------------------------------------------------------------ protocolo
    def handle(self, data):
        try:
            m = snmp.decode_msg(data)
        except Exception:
            return None
        t = m["type"]
        if t not in (snmp.GET, snmp.GETNEXT, snmp.GETBULK, snmp.SET):
            return None
        if m["community"] not in (self.ro, self.rw) or (t == snmp.SET and m["community"] != self.rw):
            return None  # como o NetVX: community errada = silencio
        v1 = m["version"] == 0
        out, err, eidx = [], 0, 0
        with self.lock:
            sysup = snmp.SYSUPTIME
            if t == snmp.GET:
                for i, (o, _, _) in enumerate(m["varbinds"], 1):
                    if o == sysup:
                        out.append((o, snmp.TIMETICKS, self.uptime()))
                    elif o in self.data:
                        out.append((o, self.data[o][0], self.data[o][1]))
                    elif v1:
                        err, eidx = 2, i
                        out = m["varbinds"]
                        break
                    else:
                        out.append((o, snmp.NOSUCHINSTANCE, None))
            elif t in (snmp.GETNEXT, snmp.GETBULK):
                reps = m["b"] if t == snmp.GETBULK else 1
                for i, (o, _, _) in enumerate(m["varbinds"], 1):
                    cur = o
                    for _ in range(max(1, reps)):
                        k = bisect.bisect_right(self.keys, cur)
                        if k >= len(self.keys):
                            if v1:
                                err, eidx = 2, i
                            else:
                                out.append((cur, snmp.ENDOFMIB, None))
                            break
                        cur = self.keys[k]
                        out.append((cur, self.data[cur][0], self.data[cur][1]))
                    if err:
                        out = m["varbinds"]
                        break
            else:  # SET
                xc = {self.mib.get(c).oid for c in XC_TODAS if self.mib.get(c)}
                if any(o[:-1] in xc for o, _, _ in m["varbinds"]):
                    for i, (o, tag, val) in enumerate(m["varbinds"], 1):
                        nd, inst = self.mib.lookup(o)
                        if o[:-1] not in xc or not nd or not nd.writable:
                            err, eidx = (2 if v1 else 17), i
                            break
                        if tag != snmp.INT and nd.base == "int":
                            err, eidx = (3 if v1 else 7), i
                            break
                        err = self._xc_setar(nd, o[-1], val, v1)
                        if err:
                            eidx = i
                            break
                    out = m["varbinds"]
                    return snmp.encode_msg(m["version"], m["community"], snmp.RESPONSE, m["reqid"], err, eidx, out)
                for i, (o, tag, val) in enumerate(m["varbinds"], 1):
                    nd, inst = self.mib.lookup(o)
                    if o not in self.data or not nd or not nd.writable:
                        err, eidx = (2 if v1 else 17), i
                        break
                    if tag != self.data[o][0] and not (tag == snmp.INT and self.data[o][0] == snmp.INT):
                        err, eidx = (3 if v1 else 7), i
                        break
                    if nd.enums and val not in nd.enums:
                        err, eidx = (3 if v1 else 10), i
                        break
                    if nd.range and isinstance(val, int) and not any(lo <= val <= hi for lo, hi in nd.range):
                        err, eidx = (3 if v1 else 10), i
                        break
                if not err:
                    for o, tag, val in m["varbinds"]:
                        self.data[o][1] = val
                        nd, _ = self.mib.lookup(o)
                        if nd and nd.name in ("utilCmdFailoverXc", "utilCmdFailbackXc") and val:
                            self._failover(nd.name, val)
                out = m["varbinds"]
        return snmp.encode_msg(m["version"], m["community"], snmp.RESPONSE, m["reqid"], err, eidx, out)


def main():
    ap = argparse.ArgumentParser(description="Simulador de NetVX a partir da vr.mib")
    from .importar import MIB_DIR
    ap.add_argument("--mib-dir", default=MIB_DIR, help="pasta com vr.mib (padrão: a MIB importada no Regente)")
    ap.add_argument("--porta", type=int, default=1161)
    ap.add_argument("--ip", default="127.0.0.1")
    ap.add_argument("--nome", default="NetVX-SIM")
    ap.add_argument("--traps-para", default=None, help="ip:porta para enviar traps")
    ap.add_argument("--intervalo", type=float, default=10.0)
    a = ap.parse_args()
    mib = Mib.load_files(find_mibs(a.mib_dir))
    ag = Agent(mib, a.nome)
    ag.ip = a.ip
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind((a.ip, a.porta))
    print(f"Simulador '{a.nome}' em {a.ip}:{a.porta} ({len(ag.data)} instâncias)", flush=True)
    if a.traps_para:
        host, port = a.traps_para.split(":")
        dest = (host, int(port))

        def gerador():
            cand = [("trapTypeVidLossRaise", 16, "Perda de vídeo na entrada SDI"),
                    ("trapTypeAudLossRaise", 2, "Perda de áudio no par 2"),
                    ("trapTypeModFltRaise", 5, "Falha de módulo"),
                    ("trapTypeNetFltRaise", 7, "Perda de sinal na interface ASI")]
            cand = [c for c in cand if mib.get(c[0])]
            while True:
                time.sleep(a.intervalo)
                with ag.lock:
                    if ag.alarms and random.random() < 0.45:
                        ag.clear_alarm(random.choice(list(ag.alarms)), dest)
                    elif cand:
                        nm, at, ds = random.choice(cand)
                        ag.raise_alarm(at, random.choice([1, 2, 3, 5]), random.choice([1, 2]), ds, nm, dest)
        threading.Thread(target=gerador, daemon=True).start()
    while True:
        data, addr = s.recvfrom(65535)
        r = ag.handle(data)
        if r:
            s.sendto(r, addr)


if __name__ == "__main__":
    main()
