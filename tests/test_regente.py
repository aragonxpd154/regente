"""Testes do Regente que rodam sem interface gráfica e sem a MIB do fabricante.

python3 -m unittest discover -s tests -v
"""
import os
import sys
import tempfile
import unittest
import zipfile

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, RAIZ)

from regente import backup_vr as bv  # noqa: E402
from regente import snmp  # noqa: E402
from regente.smi import Mib  # noqa: E402

DADOS = os.path.join(RAIZ, "tests", "dados")
MIB = os.path.join(DADOS, "teste.mib")
VR = os.path.join(DADOS, "exemplo.vr")


def carregar_mib():
    return Mib.load_files([MIB])


class TesteBer(unittest.TestCase):
    def test_ida_e_volta(self):
        vbs = [((1, 3, 6, 1, 2, 1, 1, 5, 0), snmp.OCTETS, b"NetVX"),
               ((1, 3, 6, 1, 4, 1, 99999, 1, 2, 1, 4, 12, 1), snmp.GAUGE32, 10_000_000),
               ((1, 3, 6, 1, 4, 1, 99999, 1, 1, 2, 0), snmp.INT, -1)]
        for versao in (0, 1):
            msg = snmp.encode_msg(versao, b"public", snmp.SET, 77, 0, 0, vbs)
            m = snmp.decode_msg(msg)
            self.assertEqual(m["version"], versao)
            self.assertEqual(m["community"], b"public")
            self.assertEqual(m["type"], snmp.SET)
            self.assertEqual([(o, v) for o, _t, v in m["varbinds"]], [(o, v) for o, _t, v in vbs])


class TesteMib(unittest.TestCase):
    def test_estrutura(self):
        m = carregar_mib()
        a = m.get("cfgSlotEncVidAspect")
        self.assertEqual(a.kind, "column")
        self.assertTrue(a.writable)
        self.assertEqual(a.enums[1], "aspect-16x9")
        self.assertEqual(m.get("cfgSlotEncVidBitRate").units, "bps")
        self.assertFalse(m.get("statSlotGenType").writable)
        self.assertEqual(m.get("cfgSlotEncVidState").enums, {0: "disable", 1: "enable"})
        no, inst = m.lookup(a.oid + (12, 1))
        self.assertEqual((no.name, inst), ("cfgSlotEncVidAspect", (12, 1)))


class TesteBackupVr(unittest.TestCase):
    def setUp(self):
        self.mib = carregar_mib()
        self.b = bv.ler(VR, self.mib)

    def test_cabecalho(self):
        self.assertEqual(self.b.dispositivo, "#1 TESTE")
        self.assertEqual(self.b.firmware, "8.4.5")
        self.assertEqual(self.b.data_br, "03/07/2025 11:14")

    def test_mapeamento(self):
        por_chave = {(ln.secao, ln.chave): ln for ln in self.b.linhas}
        asp = por_chave[("cfg", "slot.12/enc.1/vid/Aspect")]
        self.assertEqual((asp.node.name, asp.indice), ("cfgSlotEncVidAspect", (12, 1)))
        self.assertEqual(por_chave[("stat", "slot.12/gen/Type")].node.name, "statSlotGenType")
        self.assertIn("instrução", por_chave[("cfg", "slot.12/ip/Vc")].nota)
        self.assertIsNone(por_chave[("cfg", "slot.12/enc.1/vid/Inexistente")].node)

    def test_valores(self):
        por_chave = {ln.chave: ln for ln in self.b.mapeadas()}
        self.assertEqual(bv.para_snmp(por_chave["slot.12/enc.1/vid/Aspect"]), (snmp.INT, 1))
        self.assertEqual(bv.para_snmp(por_chave["slot.12/enc.1/vid/BitRate"])[1], 10_000_000)
        self.assertEqual(bv.para_snmp(por_chave["sys/gen/DstAction"]), (snmp.INT, 1))
        br = self.mib.get("cfgSlotEncVidBitRate")
        self.assertEqual(bv.para_texto(br, snmp.GAUGE32, 10_000_000, {"dec": 4}), "10.0000")
        asp = self.mib.get("cfgSlotEncVidAspect")
        self.assertEqual(bv.para_texto(asp, snmp.INT, 1, {"curto": True}), "16x9")

    def test_somente_leitura_e_comparacao(self):
        porta, parar, _ag = bv.iniciar_agente(self.b, self.mib)
        try:
            cli = snmp.Client("127.0.0.1", "public", "private", "2c", port=porta, timeout=1, retries=1)
            asp = self.mib.get("cfgSlotEncVidAspect").oid + (12, 1)
            self.assertEqual(cli.get_one(asp)[2], 1)
            with self.assertRaises(snmp.SnmpError):
                cli.set([(asp, snmp.INT, 0)])
            difs, total = bv.comparar(self.b, cli)
            self.assertEqual(difs, [])
            self.assertEqual(total, 5)
            cli.close()
        finally:
            parar.set()

    def test_escrever_e_ler_de_novo(self):
        vals_cfg, vals_stat = [], []
        for ln in self.b.mapeadas():
            tag, val = bv.para_snmp(ln)
            (vals_cfg if ln.secao == "cfg" else vals_stat).append((ln.node, ln.indice, tag, val))
        with tempfile.TemporaryDirectory() as tmp:
            saida = os.path.join(tmp, "volta.vr")
            bv.escrever(saida, self.b.dispositivo, self.b.firmware, vals_cfg, vals_stat, self.mib)
            with open(saida, "rb") as f:
                self.assertIn(b"\r\n", f.read())
            b2 = bv.ler(saida, self.mib)
            self.assertEqual(b2.dispositivo, "#1 TESTE")
            antes = {(ln.node.name, ln.indice): bv.para_snmp(ln) for ln in self.b.mapeadas()}
            depois = {(ln.node.name, ln.indice): bv.para_snmp(ln) for ln in b2.mapeadas()}
            self.assertEqual(antes, depois)


class TesteImportar(unittest.TestCase):
    def test_mib_de_zip(self):
        from regente import importar
        with tempfile.TemporaryDirectory() as tmp:
            z = os.path.join(tmp, "NetVx_Firmware_teste.zip")
            with zipfile.ZipFile(z, "w") as zf:
                zf.write(MIB, "firmware/mib/vr.mib")
                zf.writestr("aastra.mib", "-- vazio\n")
            dest = os.path.join(tmp, "mibs")
            feitos = importar.importar_mib(z, dest)
            self.assertEqual(sorted(feitos), ["aastra.mib", "vr.mib"])
            self.assertTrue(os.path.isfile(os.path.join(dest, "vr.mib")))

    def test_zip_sem_mib(self):
        from regente import importar
        with tempfile.TemporaryDirectory() as tmp:
            z = os.path.join(tmp, "outro.zip")
            with zipfile.ZipFile(z, "w") as zf:
                zf.writestr("leia.txt", "nada")
            with self.assertRaises(importar.ErroImportacao):
                importar.importar_mib(z, os.path.join(tmp, "mibs"))


if __name__ == "__main__":
    unittest.main()
