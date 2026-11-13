"""regente [simulador ... | importar-mib ARQ | importar-catalogo [ARQ] | --versao]"""
import sys


def principal():
    args = sys.argv[1:]
    if args and args[0] in ("--versao", "--version", "-V"):
        from . import __version__
        print(f"Regente {__version__}")
        return 0
    if args and args[0] == "simulador":
        from . import simulador
        sys.argv = ["regente simulador"] + args[1:]
        return simulador.main()
    if args and args[0] in ("importar-mib", "importar-catalogo"):
        from . import dados, importar
        dados.migrar_versao_antiga()
        try:
            if args[0] == "importar-mib":
                if len(args) < 2:
                    print("uso: regente importar-mib <NetVx_Firmware.zip | pasta | vr.mib>", file=sys.stderr)
                    return 2
                feitos = importar.importar_mib(args[1])
                print("MIB importada:", ", ".join(feitos), "->", importar.MIB_DIR)
            else:
                ini = importar.importar_catalogo(args[1] if len(args) > 1 else None)
                print("Catálogo de traps importado:", ini)
        except importar.ErroImportacao as e:
            print("erro:", e, file=sys.stderr)
            return 1
        return 0
    from .app import main
    return main()


sys.exit(principal())
