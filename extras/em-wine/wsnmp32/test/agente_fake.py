#!/usr/bin/env python3
"""Agente SNMPv1 de teste: responde GET/SET a qualquer OID (INTEGER 1) e
GETNEXT com noSuchName. Serve so para exercitar o caminho de leitura de
valores do Vidiem sem um NetVX real.  Uso: agente_fake.py [porta]"""
import socket
import sys


def tlv(tag, data):
    n = len(data)
    if n < 0x80:
        ln = bytes([n])
    elif n < 0x100:
        ln = bytes([0x81, n])
    else:
        ln = bytes([0x82, n >> 8, n & 0xff])
    return bytes([tag]) + ln + data


def rd(buf, i):
    tag = buf[i]
    n = buf[i + 1]
    i += 2
    if n & 0x80:
        k = n & 0x7f
        n = int.from_bytes(buf[i:i + k], "big")
        i += k
    return tag, buf[i:i + n], i + n


def enc_int(v):
    return tlv(2, v.to_bytes(4, "big", signed=True).lstrip(b"\x00") or b"\x00")


def main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 1161
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("127.0.0.1", port))
    print("agente fake em", port, flush=True)
    while True:
        data, addr = s.recvfrom(65535)
        try:
            _, msg, _ = rd(data, 0)
            _, ver, i = rd(msg, 0)
            _, comm, i = rd(msg, i)
            ptag, pdu, _ = rd(msg, i)
            _, rid, j = rd(pdu, 0)
            _, _, j = rd(pdu, j)
            _, _, j = rd(pdu, j)
            _, vbl, _ = rd(pdu, j)
            out = b""
            k = 0
            oids = []
            while k < len(vbl):
                _, vb, k = rd(vbl, k)
                _, oid, _ = rd(vb, 0)
                oids.append(oid)
            err = 2 if ptag == 0xA1 else 0
            for oid in oids:
                out += tlv(0x30, tlv(6, oid) + (tlv(5, b"") if err else enc_int(1)))
            resp = tlv(0xA2, tlv(2, rid) + enc_int(err) + enc_int(1 if err else 0) + tlv(0x30, out))
            s.sendto(tlv(0x30, tlv(2, ver) + tlv(4, comm) + resp), addr)
        except Exception as e:  # noqa
            print("erro:", e, flush=True)


if __name__ == "__main__":
    main()
