# -*- coding: utf-8 -*-
"""SNMP v1/v2c em Python puro: cliente sincrono (para usar em threads) e
receptor de traps. Mesma logica da wsnmp32.dll livre, ja testada com o EM."""
import os
import random
import socket
import threading
import time

INT, OCTETS, NULL, OID, SEQ = 0x02, 0x04, 0x05, 0x06, 0x30
IPADDR, COUNTER32, GAUGE32, TIMETICKS, OPAQUE, COUNTER64, UINT32 = 0x40, 0x41, 0x42, 0x43, 0x44, 0x46, 0x47
NOSUCHOBJECT, NOSUCHINSTANCE, ENDOFMIB = 0x80, 0x81, 0x82
GET, GETNEXT, RESPONSE, SET, TRAPV1, GETBULK, INFORM, TRAPV2 = 0xA0, 0xA1, 0xA2, 0xA3, 0xA4, 0xA5, 0xA6, 0xA7

ERRORS = {0: "noError", 1: "tooBig", 2: "noSuchName", 3: "badValue", 4: "readOnly", 5: "genErr",
          6: "noAccess", 7: "wrongType", 8: "wrongLength", 9: "wrongEncoding", 10: "wrongValue",
          11: "noCreation", 12: "inconsistentValue", 13: "resourceUnavailable", 14: "commitFailed",
          15: "undoFailed", 16: "authorizationError", 17: "notWritable", 18: "inconsistentName"}
ERRORS_PT = {1: "resposta grande demais", 2: "objeto inexistente", 3: "valor inválido",
             4: "somente leitura", 5: "erro genérico do equipamento", 6: "sem acesso",
             7: "tipo errado", 8: "tamanho errado", 10: "valor fora da faixa",
             12: "valor inconsistente", 13: "recurso indisponível", 14: "falha ao gravar",
             17: "não gravável"}

SYSUPTIME = (1, 3, 6, 1, 2, 1, 1, 3, 0)
SNMPTRAPOID = (1, 3, 6, 1, 6, 3, 1, 1, 4, 1, 0)
SNMPTRAPENT = (1, 3, 6, 1, 6, 3, 1, 1, 4, 3, 0)
STDTRAPS = (1, 3, 6, 1, 6, 3, 1, 1, 5)


class SnmpError(Exception):
    pass


class SnmpTimeout(SnmpError):
    pass


class SnmpPduError(SnmpError):
    def __init__(self, status, index, varbinds):
        self.status, self.index, self.varbinds = status, index, varbinds
        nome = ERRORS_PT.get(status, ERRORS.get(status, str(status)))
        super().__init__(f"{nome} (erro {status}, item {index})")


# ------------------------------------------------------------------ BER

def _len(n):
    if n < 0x80:
        return bytes([n])
    b = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(b)]) + b


def tlv(tag, data):
    return bytes([tag]) + _len(len(data)) + data


def enc_int(v, tag=INT):
    v = int(v)
    n = max(1, (v.bit_length() + 8) // 8)
    return tlv(tag, v.to_bytes(n, "big", signed=True))


def enc_uint(v, tag):
    v = int(v) & 0xFFFFFFFFFFFFFFFF
    n = max(1, (v.bit_length() + 8) // 8)
    return tlv(tag, v.to_bytes(n, "big", signed=False))


def enc_oid(oid):
    oid = tuple(oid)
    if len(oid) < 2:
        oid = oid + (0,) * (2 - len(oid))
    out = bytearray()

    def sub(v):
        tmp = [v & 0x7F]
        v >>= 7
        while v:
            tmp.append(0x80 | (v & 0x7F))
            v >>= 7
        out.extend(reversed(tmp))
    sub(oid[0] * 40 + oid[1])
    for v in oid[2:]:
        sub(v)
    return tlv(OID, bytes(out))


def enc_value(tag, val):
    if tag == INT:
        return enc_int(val)
    if tag in (OCTETS, OPAQUE):
        return tlv(tag, val if isinstance(val, (bytes, bytearray)) else str(val).encode("utf-8"))
    if tag == IPADDR:
        if isinstance(val, str):
            val = socket.inet_aton(val)
        return tlv(tag, bytes(val))
    if tag == OID:
        return enc_oid(val)
    if tag in (COUNTER32, GAUGE32, TIMETICKS, UINT32, COUNTER64):
        return enc_uint(val, tag)
    if tag in (NOSUCHOBJECT, NOSUCHINSTANCE, ENDOFMIB):
        return tlv(tag, b"")
    return tlv(NULL, b"")


def enc_vbl(varbinds):
    return tlv(SEQ, b"".join(tlv(SEQ, enc_oid(o) + enc_value(t, v)) for o, t, v in varbinds))


def encode_msg(version, community, pdu_type, reqid, a, b, varbinds):
    if isinstance(community, str):
        community = community.encode("utf-8")
    pdu = tlv(pdu_type, enc_int(reqid) + enc_int(a) + enc_int(b) + enc_vbl(varbinds))
    return tlv(SEQ, enc_int(version) + tlv(OCTETS, community) + pdu)


def _rd(buf, i):
    if i + 2 > len(buf):
        raise SnmpError("mensagem truncada")
    tag = buf[i]
    n = buf[i + 1]
    i += 2
    if n & 0x80:
        k = n & 0x7F
        n = int.from_bytes(buf[i:i + k], "big")
        i += k
    if i + n > len(buf):
        raise SnmpError("mensagem truncada")
    return tag, buf[i:i + n], i + n


def dec_oid(b):
    out = []
    acc = 0
    for c in b:
        acc = (acc << 7) | (c & 0x7F)
        if not c & 0x80:
            if not out:
                out.extend((min(acc // 40, 2), acc - 40 * min(acc // 40, 2)))
            else:
                out.append(acc)
            acc = 0
    return tuple(out)


def dec_value(tag, b):
    if tag == INT:
        return int.from_bytes(b, "big", signed=True) if b else 0
    if tag in (COUNTER32, GAUGE32, TIMETICKS, UINT32, COUNTER64):
        return int.from_bytes(b, "big", signed=False) if b else 0
    if tag == OID:
        return dec_oid(b)
    if tag == NULL or tag in (NOSUCHOBJECT, NOSUCHINSTANCE, ENDOFMIB):
        return None
    return bytes(b)


def dec_vbl(b):
    out = []
    i = 0
    while i < len(b):
        _, vb, i = _rd(b, i)
        _, o, j = _rd(vb, 0)
        t, v, _ = _rd(vb, j)
        out.append((dec_oid(o), t, dec_value(t, v)))
    return out


def decode_msg(data):
    """Devolve dict: version, community, type, reqid, a, b, varbinds (+ campos v1 trap)."""
    _, msg, _ = _rd(data, 0)
    _, ver, i = _rd(msg, 0)
    _, comm, i = _rd(msg, i)
    ptag, pdu, _ = _rd(msg, i)
    m = {"version": int.from_bytes(ver, "big"), "community": bytes(comm), "type": ptag}
    if ptag == TRAPV1:
        _, ent, j = _rd(pdu, 0)
        _, addr, j = _rd(pdu, j)
        _, gen, j = _rd(pdu, j)
        _, spec, j = _rd(pdu, j)
        _, ts, j = _rd(pdu, j)
        _, vbl, _ = _rd(pdu, j)
        m.update(enterprise=dec_oid(ent), agent=socket.inet_ntoa(bytes(addr)) if len(addr) == 4 else "",
                 generic=dec_value(INT, gen), specific=dec_value(INT, spec),
                 timestamp=dec_value(TIMETICKS, ts), varbinds=dec_vbl(vbl), reqid=0, a=0, b=0)
    else:
        _, rid, j = _rd(pdu, 0)
        _, a, j = _rd(pdu, j)
        _, b, j = _rd(pdu, j)
        _, vbl, _ = _rd(pdu, j)
        m.update(reqid=dec_value(INT, rid), a=dec_value(INT, a), b=dec_value(INT, b), varbinds=dec_vbl(vbl))
    return m


def v1_to_v2(m):
    """Converte trap v1 para a forma v2 (RFC 1908/2576)."""
    g, s, ent = m["generic"], m["specific"], m["enterprise"]
    trapoid = STDTRAPS + (g + 1,) if 0 <= g < 6 else ent + (0, s)
    vbs = [(SYSUPTIME, TIMETICKS, m["timestamp"]), (SNMPTRAPOID, OID, trapoid)] + m["varbinds"]
    vbs.append((SNMPTRAPENT, OID, ent))
    return vbs


# ------------------------------------------------------------------ cliente

class Client:
    """Cliente SNMP para um equipamento. Metodos bloqueantes; use em threads."""

    def __init__(self, host, community="public", write_community=None, version=1,
                 port=161, timeout=1.0, retries=2, log=None):
        self.host = host
        self.port = int(os.environ.get("REGENTE_AGENT_PORT", port)) if port == 161 else port
        self.community = community
        self.write_community = write_community or community
        # 0 = SNMPv1 (padrao do NetVX), 1 = SNMPv2c
        self.version = 0 if str(version).lower() in ("0", "1", "v1") else 1
        self.timeout = timeout
        self.retries = retries
        self.log = log
        self._lock = threading.Lock()
        self._sock = None
        self._reqid = random.randint(1000, 1 << 30)

    def close(self):
        if self._sock:
            self._sock.close()
            self._sock = None

    def _request(self, pdu_type, varbinds, a=0, b=0, community=None):
        with self._lock:
            if self._sock is None:
                self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            self._reqid = (self._reqid + 1) & 0x7FFFFFFF
            rid = self._reqid
            pkt = encode_msg(self.version, community or self.community, pdu_type, rid, a, b, varbinds)
            addr = (socket.gethostbyname(self.host), self.port)
            for attempt in range(self.retries + 1):
                self._sock.sendto(pkt, addr)
                deadline = time.monotonic() + self.timeout
                while True:
                    left = deadline - time.monotonic()
                    if left <= 0:
                        break
                    self._sock.settimeout(left)
                    try:
                        data, frm = self._sock.recvfrom(65535)
                    except socket.timeout:
                        break
                    except OSError as e:
                        raise SnmpError(f"erro de rede: {e}")
                    try:
                        m = decode_msg(data)
                    except Exception:
                        continue
                    if m["type"] == RESPONSE and m["reqid"] == rid:
                        if self.log:
                            self.log(self.host, pdu_type, varbinds, m)
                        if m["a"]:
                            raise SnmpPduError(m["a"], m["b"], m["varbinds"])
                        return m["varbinds"]
            raise SnmpTimeout(f"{self.host} não respondeu")

    def get(self, oids):
        oids = [tuple(o) for o in oids]
        return self._request(GET, [(o, NULL, None) for o in oids])

    def get_one(self, oid):
        return self.get([oid])[0]

    def getnext(self, oids):
        return self._request(GETNEXT, [(tuple(o), NULL, None) for o in oids])

    def getbulk(self, oids, max_rep=20, non_rep=0):
        return self._request(GETBULK, [(tuple(o), NULL, None) for o in oids], non_rep, max_rep)

    def set(self, varbinds):
        return self._request(SET, [(tuple(o), t, v) for o, t, v in varbinds], community=self.write_community)

    def walk(self, root, limit=100000, cancel=None):
        """Gera (oid, tag, valor) da subarvore. Usa GETBULK no v2c."""
        root = tuple(root)
        cur = root
        n = 0
        while n < limit:
            if cancel and cancel.is_set():
                return
            try:
                vbs = self.getbulk([cur], 25) if self.version == 1 else self.getnext([cur])
            except SnmpPduError as e:
                if e.status == 2:  # v1 noSuchName = fim da MIB
                    return
                raise
            if not vbs:
                return
            for o, t, v in vbs:
                if t == ENDOFMIB or o[:len(root)] != root or o <= cur:
                    return
                yield o, t, v
                cur = o
                n += 1

    def table(self, columns, limit=5000, cancel=None):
        """Le colunas de uma tabela. Devolve {indice(tupla): {coluna_oid: (tag, valor)}}."""
        rows = {}
        for col in columns:
            col = tuple(col)
            for o, t, v in self.walk(col, limit, cancel):
                rows.setdefault(o[len(col):], {})[col] = (t, v)
        return rows


# ------------------------------------------------------------------ traps

class TrapReceiver(threading.Thread):
    """Escuta traps v1/v2c/inform. callback(trap_dict) e chamado na thread do receptor."""

    def __init__(self, callback, port=None, bind="0.0.0.0"):
        super().__init__(daemon=True, name="receptor-traps")
        self.callback = callback
        self.bind_addr = bind
        self.ports = [port] if port else [162, 10162]
        self.port = None
        self.error = None
        self.sock = None
        self._stop = threading.Event()

    def open(self):
        last = None
        for p in self.ports:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind((self.bind_addr, p))
            except OSError as e:
                last = e
                s.close()
                continue
            s.settimeout(0.5)
            self.sock, self.port = s, p
            return True
        self.error = str(last)
        return False

    def stop(self):
        self._stop.set()

    def run(self):
        while not self._stop.is_set():
            try:
                data, (ip, port) = self.sock.recvfrom(65535)
            except socket.timeout:
                continue
            except OSError:
                break
            try:
                m = decode_msg(data)
            except Exception:
                continue
            if m["type"] == TRAPV1:
                vbs = v1_to_v2(m)
            elif m["type"] in (TRAPV2, INFORM):
                vbs = m["varbinds"]
                if m["type"] == INFORM:
                    ack = encode_msg(m["version"], m["community"], RESPONSE, m["reqid"], 0, 0, vbs)
                    self.sock.sendto(ack, (ip, port))
            else:
                continue
            trapoid = next((v for o, t, v in vbs if o == SNMPTRAPOID), None)
            uptime = next((v for o, t, v in vbs if o == SYSUPTIME), None)
            extra = [(o, t, v) for o, t, v in vbs if o not in (SYSUPTIME, SNMPTRAPOID)]
            try:
                self.callback({"source": ip, "version": m["version"], "community": m["community"],
                               "trapoid": tuple(trapoid or ()), "uptime": uptime, "varbinds": extra,
                               "time": time.time(), "agent": m.get("agent") or ip})
            except Exception as e:  # nao derruba o receptor
                print("erro processando trap:", e)


def send_trap(host, port, community, trapoid, varbinds, version=1, uptime=0, origem=None):
    """Envia uma trap v2c (usado pelo simulador e pelos testes)."""
    vbs = [(SYSUPTIME, TIMETICKS, uptime), (SNMPTRAPOID, OID, tuple(trapoid))] + list(varbinds)
    pkt = encode_msg(version, community, TRAPV2, random.randint(1, 1 << 30), 0, 0, vbs)
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    if origem:
        s.bind((origem, 0))
    s.sendto(pkt, (host, port))
    s.close()
