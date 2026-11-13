# -*- coding: utf-8 -*-
"""Leitor de MIB SMIv2 sem dependencias.

Le arquivos de MIB (ex.: vr.mib do NetVX, aastra.mib) e monta uma arvore de
objetos com OID, tipo, enumeracoes, faixas, acesso, descricao e indices de
tabela. Feito para as MIBs da Harris, mas segue o SMIv2 em geral.
"""
import json
import os
import re

KNOWN_ROOTS = {
    "ccitt": (0,), "iso": (1,), "joint-iso-ccitt": (2,),
    "org": (1, 3), "dod": (1, 3, 6), "internet": (1, 3, 6, 1),
    "directory": (1, 3, 6, 1, 1), "mgmt": (1, 3, 6, 1, 2), "mib-2": (1, 3, 6, 1, 2, 1),
    "system": (1, 3, 6, 1, 2, 1, 1), "experimental": (1, 3, 6, 1, 3), "private": (1, 3, 6, 1, 4),
    "enterprises": (1, 3, 6, 1, 4, 1), "snmpV2": (1, 3, 6, 1, 6),
    "snmpModules": (1, 3, 6, 1, 6, 3),
    # AASTRA-MIB (Harris), caso o aastra.mib nao seja carregado
    "aastra": (1, 3, 6, 1, 4, 1, 11268), "aastraProducts": (1, 3, 6, 1, 4, 1, 11268, 1),
    "aastraMibs": (1, 3, 6, 1, 4, 1, 11268, 2),
}

# tipo base -> categoria usada pelo app
BASE_TYPES = {
    "INTEGER": "int", "Integer32": "int", "Unsigned32": "uint", "Gauge32": "uint",
    "Counter32": "counter", "Counter64": "counter64", "TimeTicks": "timeticks",
    "IpAddress": "ip", "OCTET STRING": "octets", "OBJECT IDENTIFIER": "oid",
    "Opaque": "octets", "BITS": "bits",
    # SNMPv2-TC
    "DisplayString": "string", "MacAddress": "mac", "PhysAddress": "mac",
    "TruthValue": "int", "RowStatus": "int", "DateAndTime": "octets", "TimeStamp": "timeticks",
    "TestAndIncr": "int", "AutonomousType": "oid", "VariablePointer": "oid",
    "TimeInterval": "int", "StorageType": "int", "TDomain": "oid", "TAddress": "octets",
    "InstancePointer": "oid", "RowPointer": "oid",
}
TC_ENUMS = {
    "TruthValue": {1: "true", 2: "false"},
    "RowStatus": {1: "active", 2: "notInService", 3: "notReady", 4: "createAndGo",
                  5: "createAndWait", 6: "destroy"},
}

_TOKEN = re.compile(r'"[^"]*"|::=|\.\.|[{}()\[\],;|]|[A-Za-z0-9_][A-Za-z0-9_\-]*|-?\d+|\S')
MACROS = {"MODULE-IDENTITY", "OBJECT-IDENTITY", "OBJECT-TYPE", "NOTIFICATION-TYPE",
          "OBJECT-GROUP", "NOTIFICATION-GROUP", "MODULE-COMPLIANCE", "AGENT-CAPABILITIES",
          "TRAP-TYPE"}


def _strip_comments(text):
    out = []
    for line in text.splitlines():
        res, i, in_str = [], 0, False
        while i < len(line):
            c = line[i]
            if c == '"':
                in_str = not in_str
                res.append(c)
                i += 1
            elif not in_str and line.startswith("--", i):
                j = line.find("--", i + 2)
                if j < 0:
                    break
                i = j + 2
            else:
                res.append(c)
                i += 1
        out.append("".join(res))
    return "\n".join(out)


def _tokens(text):
    return _TOKEN.findall(_strip_comments(text))


def _balanced(toks, i, open_, close):
    """toks[i] == open_; devolve (lista interna, indice apos o fechamento)."""
    depth, j = 0, i
    while j < len(toks):
        if toks[j] == open_:
            depth += 1
        elif toks[j] == close:
            depth -= 1
            if depth == 0:
                return toks[i + 1:j], j + 1
        j += 1
    return toks[i + 1:], len(toks)


def _parse_syntax(toks, i):
    """Le uma clausula de tipo a partir de toks[i]. Devolve (dict, prox_indice)."""
    syn = {}
    t = toks[i]
    if t == "SEQUENCE" and toks[i + 1] == "OF":
        syn["type"] = "SEQUENCE OF"
        syn["of"] = toks[i + 2]
        return syn, i + 3
    if t == "OCTET" and toks[i + 1] == "STRING":
        syn["type"], i = "OCTET STRING", i + 2
    elif t == "OBJECT" and toks[i + 1] == "IDENTIFIER":
        syn["type"], i = "OBJECT IDENTIFIER", i + 2
    else:
        syn["type"], i = t, i + 1
    if i < len(toks) and toks[i] == "{":
        inner, i = _balanced(toks, i, "{", "}")
        enums = {}
        k = 0
        while k < len(inner):
            if k + 3 < len(inner) and inner[k + 1] == "(":
                try:
                    enums[int(inner[k + 2])] = inner[k]
                except ValueError:
                    pass
                k += 4
            else:
                k += 1
        syn["enums"] = enums
    if i < len(toks) and toks[i] == "(":
        inner, i = _balanced(toks, i, "(", ")")
        is_size = inner[:1] == ["SIZE"]
        if is_size:
            inner = inner[2:-1] if inner[1:2] == ["("] else inner[1:]
        ranges = []
        k = 0
        while k < len(inner):
            if inner[k] in ("|", ","):
                k += 1
                continue
            lo = inner[k]
            hi = lo
            if k + 2 < len(inner) and inner[k + 1] == "..":
                hi = inner[k + 2]
                k += 3
            else:
                k += 1
            try:
                ranges.append((_num(lo), _num(hi)))
            except ValueError:
                pass
        syn["size" if is_size else "range"] = ranges
    return syn, i


def _num(s):
    if s.startswith("'") and s.lower().endswith("'h"):
        return int(s[1:-2], 16)
    return int(s)


class Node:
    __slots__ = ("name", "oid", "kind", "macro", "syntax", "access", "status", "description",
                 "units", "index", "augments", "defval", "objects", "parent", "children",
                 "base", "enums", "range", "size", "tc", "hint", "module")

    def __init__(self, name):
        self.name = name
        self.oid = None
        self.kind = "node"
        self.macro = None
        self.syntax = None
        self.access = None
        self.status = None
        self.description = ""
        self.units = None
        self.index = []
        self.augments = None
        self.defval = None
        self.objects = []
        self.parent = None
        self.children = []
        self.base = None
        self.enums = {}
        self.range = None
        self.size = None
        self.tc = None
        self.hint = None
        self.module = None

    @property
    def oid_str(self):
        return ".".join(map(str, self.oid)) if self.oid else ""

    @property
    def writable(self):
        return self.access in ("read-write", "read-create", "write-only")

    @property
    def readable(self):
        return self.access in ("read-only", "read-write", "read-create", "accessible-for-notify")

    def short_desc(self):
        d = " ".join(self.description.split())
        return d.split(". ")[0][:160] if d else ""

    def to_json(self):
        return {k: getattr(self, k) for k in (
            "name", "oid", "kind", "macro", "access", "status", "description", "units", "index",
            "augments", "objects", "parent", "base", "range", "size", "tc", "hint", "module")} | {
            "enums": {str(k): v for k, v in self.enums.items()}}


class Mib:
    """Conjunto de MIBs carregadas."""

    def __init__(self):
        self.nodes = {}      # nome -> Node
        self.by_oid = {}     # tupla OID -> Node
        self.tcs = {}        # nome -> dict de sintaxe
        self.modules = []
        self._pending = []   # (nome, pai, subids)

    # ---------------------------------------------------------------- carga
    def load(self, path):
        with open(path, encoding="latin-1") as f:
            toks = _tokens(f.read())
        self._parse(toks)
        self._resolve()

    def _parse(self, toks):
        i, n = 0, len(toks)
        module = None
        while i < n:
            t = toks[i]
            if i + 2 < n and toks[i + 1] == "DEFINITIONS" and toks[i + 2] == "::=":
                module = t
                self.modules.append(t)
                i += 3
                continue
            if t == "IMPORTS":
                while i < n and toks[i] != ";":
                    i += 1
                i += 1
                continue
            # nome OBJECT IDENTIFIER ::= { ... }
            if i + 3 < n and toks[i + 1] == "OBJECT" and toks[i + 2] == "IDENTIFIER" and toks[i + 3] == "::=":
                inner, i = _balanced(toks, i + 4, "{", "}")
                self._add_oid(t, inner, module)
                continue
            # Nome ::= TEXTUAL-CONVENTION / SEQUENCE / tipo
            if i + 1 < n and toks[i + 1] == "::=" and t[:1].isupper():
                j = i + 2
                if toks[j] == "TEXTUAL-CONVENTION":
                    tc = {}
                    j += 1
                    while j < n:
                        if toks[j] == "DISPLAY-HINT":
                            tc["hint"] = toks[j + 1].strip('"')
                            j += 2
                        elif toks[j] in ("STATUS",):
                            j += 2
                        elif toks[j] in ("DESCRIPTION", "REFERENCE"):
                            if toks[j] == "DESCRIPTION":
                                tc["description"] = toks[j + 1].strip('"')
                            j += 2
                        elif toks[j] == "SYNTAX":
                            syn, j = _parse_syntax(toks, j + 1)
                            tc.update(syn)
                            break
                        else:
                            j += 1
                    self.tcs[t] = tc
                    i = j
                    continue
                if toks[j] == "SEQUENCE" and toks[j + 1] == "{":
                    _, i = _balanced(toks, j + 1, "{", "}")
                    continue
                if toks[j] == "[":  # tipo com tag de aplicacao
                    while j < n and toks[j] != "]":
                        j += 1
                    j += 1
                    if toks[j] == "IMPLICIT":
                        j += 1
                syn, i = _parse_syntax(toks, j)
                self.tcs[t] = syn
                continue
            # nome MACRO ... ::= { pai n }
            if i + 1 < n and toks[i + 1] in MACROS and t[:1].islower():
                macro = toks[i + 1]
                node = self.nodes.get(t) or Node(t)
                node.macro = macro
                node.module = module
                j = i + 2
                while j < n and toks[j] != "::=":
                    k = toks[j]
                    if k == "SYNTAX" and macro == "OBJECT-TYPE":
                        node.syntax, j = _parse_syntax(toks, j + 1)
                        continue
                    if k in ("MAX-ACCESS", "ACCESS") and macro == "OBJECT-TYPE":
                        node.access = toks[j + 1]
                        j += 2
                        continue
                    if k == "STATUS":
                        node.status = toks[j + 1]
                        j += 2
                        continue
                    if k == "DESCRIPTION" and toks[j + 1].startswith('"'):
                        node.description = toks[j + 1][1:-1]
                        j += 2
                        continue
                    if k == "UNITS":
                        node.units = toks[j + 1].strip('"')
                        j += 2
                        continue
                    if k == "INDEX" and toks[j + 1] == "{":
                        inner, j = _balanced(toks, j + 1, "{", "}")
                        node.index = [x for x in inner if x not in (",", "IMPLIED")]
                        continue
                    if k == "AUGMENTS" and toks[j + 1] == "{":
                        inner, j = _balanced(toks, j + 1, "{", "}")
                        node.augments = inner[0] if inner else None
                        continue
                    if k == "DEFVAL" and toks[j + 1] == "{":
                        inner, j = _balanced(toks, j + 1, "{", "}")
                        node.defval = " ".join(inner)
                        continue
                    if k in ("OBJECTS", "NOTIFICATIONS", "VARIABLES") and toks[j + 1] == "{":
                        inner, j = _balanced(toks, j + 1, "{", "}")
                        if macro in ("NOTIFICATION-TYPE", "TRAP-TYPE"):
                            node.objects = [x for x in inner if x != ","]
                        continue
                    if macro == "MODULE-COMPLIANCE" and k == "MODULE":
                        j += 1
                        continue
                    j += 1
                if j >= n:
                    break
                if macro == "TRAP-TYPE":
                    i = j + 2  # v1: ::= numero (ignorado)
                    continue
                inner, i = _balanced(toks, j + 1, "{", "}")
                self.nodes[t] = node
                self._add_oid(t, inner, module, node)
                continue
            i += 1

    def _add_oid(self, name, inner, module, node=None):
        parts = [x for x in inner if x not in (",",)]
        if node is None:
            node = self.nodes.get(name) or Node(name)
            node.module = module
            self.nodes[name] = node
        parent = parts[0] if parts else None
        subids = []
        for p in parts[1:]:
            m = re.match(r"^[A-Za-z][\w-]*\((\d+)\)$", p)
            if p.isdigit():
                subids.append(int(p))
            elif m:
                subids.append(int(m.group(1)))
        # forma nome(num) tokenizada separada: x ( 1 )
        if not subids:
            nums = [int(x) for x in parts if x.isdigit()]
            subids = nums
        if parent and parent[0].isdigit():
            node.oid = tuple(int(x) for x in parts if x.isdigit())
        else:
            self._pending.append((name, parent, tuple(subids)))

    def _resolve(self):
        changed = True
        while changed and self._pending:
            changed = False
            rest = []
            for name, parent, subids in self._pending:
                base = None
                if parent in self.nodes and self.nodes[parent].oid:
                    base = self.nodes[parent].oid
                elif parent in KNOWN_ROOTS:
                    base = KNOWN_ROOTS[parent]
                if base is None:
                    rest.append((name, parent, subids))
                    continue
                self.nodes[name].oid = base + subids
                self.nodes[name].parent = parent
                changed = True
            self._pending = rest
        self.by_oid = {nd.oid: nd for nd in self.nodes.values() if nd.oid}
        for nd in self.nodes.values():
            nd.children = []
        for nd in sorted(self.by_oid.values(), key=lambda x: x.oid):
            par = self.by_oid.get(nd.oid[:-1])
            if par:
                par.children.append(nd.name)
                nd.parent = par.name
        for nd in self.nodes.values():
            self._classify(nd)

    def _resolve_type(self, syn, depth=0):
        """Segue as TEXTUAL-CONVENTIONs ate o tipo base."""
        info = {"base": None, "enums": {}, "range": None, "size": None, "tc": None, "hint": None}
        if not syn:
            return info
        t = syn.get("type")
        if syn.get("enums"):
            info["enums"] = dict(syn["enums"])
        info["range"] = syn.get("range")
        info["size"] = syn.get("size")
        if t in self.tcs and depth < 8:
            sub = self._resolve_type(self.tcs[t], depth + 1)
            info["tc"] = t
            info["hint"] = self.tcs[t].get("hint") or sub["hint"]
            info["base"] = sub["base"]
            info["enums"] = info["enums"] or sub["enums"]
            info["range"] = info["range"] or sub["range"]
            info["size"] = info["size"] or sub["size"]
            if t == "DisplayString":
                info["base"] = "string"
            return info
        info["base"] = BASE_TYPES.get(t, "octets" if t else None)
        if t in TC_ENUMS and not info["enums"]:
            info["enums"] = dict(TC_ENUMS[t])
        if t in ("DisplayString", "MacAddress", "PhysAddress", "TruthValue", "RowStatus"):
            info["tc"] = t
        return info

    def _classify(self, nd):
        if nd.macro == "OBJECT-TYPE":
            syn = nd.syntax or {}
            if syn.get("type") == "SEQUENCE OF":
                nd.kind = "table"
            elif nd.index or nd.augments:
                nd.kind = "row"
            else:
                par = self.nodes.get(nd.parent)
                nd.kind = "column" if par is not None and (par.index or par.augments) else "scalar"
            info = self._resolve_type(syn)
            nd.base, nd.enums, nd.range, nd.size = info["base"], info["enums"], info["range"], info["size"]
            nd.tc, nd.hint = info["tc"], info["hint"]
        elif nd.macro in ("NOTIFICATION-TYPE", "TRAP-TYPE"):
            nd.kind = "notification"
        elif nd.macro in ("OBJECT-GROUP", "NOTIFICATION-GROUP", "MODULE-COMPLIANCE"):
            nd.kind = "group"
        else:
            nd.kind = "node"

    # ---------------------------------------------------------------- consulta
    def get(self, name):
        return self.nodes.get(name)

    def lookup(self, oid):
        """Devolve (Node, sufixo de instancia) para um OID numerico."""
        oid = tuple(oid)
        for cut in range(len(oid), 0, -1):
            nd = self.by_oid.get(oid[:cut])
            if nd:
                return nd, oid[cut:]
        return None, oid

    def oid_name(self, oid):
        nd, inst = self.lookup(oid)
        if not nd:
            return ".".join(map(str, oid))
        return nd.name + ("." + ".".join(map(str, inst)) if inst else "")

    def columns(self, table_name):
        tbl = self.nodes[table_name]
        row = self.nodes[tbl.children[0]] if tbl.children else None
        if not row:
            return None, []
        cols = [self.nodes[c] for c in row.children]
        return row, cols

    def index_columns(self, row):
        """Colunas de indice da linha (seguindo AUGMENTS)."""
        if row.augments and row.augments in self.nodes:
            row = self.nodes[row.augments]
        return [self.nodes[n] for n in row.index if n in self.nodes]

    def format_value(self, node, tag, val):
        """Texto legivel para um valor vindo do equipamento."""
        if tag in (0x80, 0x81, 0x82):
            return {0x80: "(sem objeto)", 0x81: "(sem instância)", 0x82: "(fim da MIB)"}[tag]
        if node is not None and node.enums and isinstance(val, int):
            return node.enums.get(val, str(val))
        if tag == 0x40 and isinstance(val, (bytes, bytearray)) and len(val) == 4:
            return ".".join(str(b) for b in val)
        if tag == 0x43 and isinstance(val, int):
            s = val // 100
            d, s = divmod(s, 86400)
            h, s = divmod(s, 3600)
            m, s = divmod(s, 60)
            return (f"{d}d " if d else "") + f"{h:02d}:{m:02d}:{s:02d}"
        if tag == 0x06:
            return self.oid_name(val)
        if isinstance(val, (bytes, bytearray)):
            if node is not None and node.base == "mac" or (node is not None and node.tc == "MacAddress"):
                return ":".join(f"{b:02x}" for b in val)
            try:
                txt = bytes(val).decode("utf-8")
                if all(c.isprintable() or c in "\r\n\t" for c in txt):
                    return txt
            except UnicodeDecodeError:
                pass
            return " ".join(f"{b:02X}" for b in val)
        if node is not None and node.units and isinstance(val, int):
            return f"{val} {node.units}"
        return str(val)

    # ---------------------------------------------------------------- cache
    @classmethod
    def load_files(cls, paths):
        mib = cls()
        for p in paths:
            with open(p, encoding="latin-1") as f:
                mib._parse(_tokens(f.read()))
        mib._resolve()
        return mib


def find_mibs(*dirs):
    out = []
    for d in dirs:
        if d and os.path.isdir(d):
            for fn in sorted(os.listdir(d)):
                if fn.lower().endswith((".mib", ".my")):
                    out.append(os.path.join(d, fn))
    # aastra primeiro (registro da enterprise), depois as outras
    out.sort(key=lambda p: (0 if "aastra" in os.path.basename(p).lower() else 1, p))
    return out


if __name__ == "__main__":
    import sys
    m = Mib.load_files(sys.argv[1:])
    kinds = {}
    for nd in m.nodes.values():
        kinds[nd.kind] = kinds.get(nd.kind, 0) + 1
    print("modulos:", m.modules)
    print("tipos:", kinds)
    print("sem OID:", [p[0] for p in m._pending][:20])
    print("graváveis:", sum(1 for nd in m.nodes.values() if nd.writable))
    print(json.dumps(m.get("statSlotGenType").to_json(), ensure_ascii=False)[:600])
