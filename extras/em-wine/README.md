# Vidiem EM para Linux (Zorin OS)

Roda o **Harris Vidiem Element Management System 5.6.0** (gerência de NetVX e FlexiCoder) no Zorin OS / Ubuntu usando o Wine, **com SNMP funcionando de verdade**.

> Os binários da Harris **não fazem parte deste projeto**. O instalador usa o pacote original que você já tem (`62cc7b09-5.6.0.tar.gz` ou a pasta `5.6.0`). Aqui ficam só as peças livres. Por isso dá para publicar no GitHub sem problema.

## Por que não basta "rodar no Wine"

O `Em.exe` abre no Wine, mas esbarra em dois problemas:

| Problema | Causa | Solução deste projeto |
|---|---|---|
| Não conversa com nenhum equipamento | A `wsnmp32.dll` (WinSNMP) do Wine é só um *stub*: todas as funções estão vazias | **`wsnmp32/`**: uma WinSNMP completa e livre (SNMPv1/v2c sobre UDP), compilada como DLL do Windows |
| Login trava ou fecha o programa | O Vidiem valida o login por NTLM (loopback SSPI do Windows NT). No Wine isso exige Samba + winbind configurados | **`libexec/ntlm_auth`**: um auxiliar que fala o protocolo que o Wine espera e confere a **senha do usuário do Linux** |

O instalador também grava no registro do Wine as chaves que o instalador original da Harris criava (`InstallDir`, `TrapServiceDir`). Sem elas o EM grava os dados na pasta errada e não encontra o `Config\Trap.ini`.

## Instalação no Zorin OS

```bash
git clone https://github.com/aragonxpd154/regente.git
cd regente/extras/em-wine
make -C wsnmp32        # compila a WinSNMP (precisa do mingw-w64)
./instalar-em-wine.sh --dependencias ~/Downloads/62cc7b09-5.6.0.tar.gz
```

`--dependencias` instala o Wine 32 bits (`wine` + `wine32:i386`) e pede `sudo`. Só é preciso na primeira vez. Depois disso, `./instalar-em-wine.sh <pacote>` reinstala ou atualiza sem apagar os dispositivos já cadastrados.

Tudo fica no seu usuário, sem mexer no sistema:

```
~/.local/share/vidiem-em/
├── prefix/                       prefixo Wine 32 bits só do Vidiem
│   └── drive_c/Program Files/Harris/Vidiem/5.6.0/   (Program, Config, Data, Docs…)
├── libexec/ntlm_auth             auxiliar de login
├── logs/                         logs do modo --debug
└── desinstalar.sh
~/.local/bin/vidiem-em            lançador
~/.local/share/applications/vidiem-em.desktop   atalho no menu
```

## Uso

Abra **Vidiem EM (Windows/Wine)** no menu do Zorin, ou rode `vidiem-em` no terminal.

**Login:**
- **Login:** o seu usuário do Linux (ex.: `marcos`)
- **Password:** a sua senha do Linux
- **Domain:** qualquer valor (é ignorado)

O usuário entra com nível **Supervise**, igual a um administrador no Windows. Para entrar sem validar a senha (por exemplo, numa máquina de bancada), use `VIDIEM_LOGIN=livre vidiem`.

### Outros comandos do lançador

| Comando | O que faz |
|---|---|
| `vidiem-em --debug` | Abre gravando três logs em `~/.local/share/vidiem-em/logs/`: **todas as PDUs SNMP** (OIDs, valores, retransmissões, timeouts), o login e os erros do Wine |
| `vidiem-em --pasta` | Abre a pasta de instalação (para copiar `Data\Devices` de outra máquina, por exemplo) |

O log SNMP do `--debug` é bem útil para diagnosticar um NetVX que não responde:

```
TX GET v1 10.1.1.20:161 reqid=1347002 nvb=3
    1.3.6.1.4.1.11268.2.1.1.2.2.10.0 = NULL
TX retransmissao reqid=1347002 para 10.1.1.20 (restam 3)
...
TIMEOUT reqid=1347002 10.1.1.20
```

### Trazer os dispositivos do PC Windows

Copie `C:\Program Files\Harris\Vidiem\5.6.0\Data\Devices\*` (e `Data\Users\*`, se houver) para a pasta `Data/Devices` que o `vidiem-em --pasta` abre.

### Dica: campo de IP do cadastro

O controle de endereço IP do Wine às vezes "pula" um octeto enquanto você digita (ele avança sozinho após 3 dígitos). Depois de salvar, **confira o IP na lista de Devices**. Se estiver errado, use *Properties*: clique no 1º octeto, apague, e digite `10` `.` `1` `.` `1` `.` `20` devagar.

## Traps: ponto de atenção

Nos testes, o EM **não escuta a porta 162 diretamente**. Ele lê arquivos `*.log` que um **serviço de traps separado do Vidiem** grava em `TrapServiceDir\Log`. Esse serviço **não está** no pacote `5.6.0` enviado. Sem ele, o indicador da barra de status fica em *Inactive* e o *Trap Log* fica vazio. Leitura, configuração e polling de status funcionam normalmente.

A `wsnmp32.dll` deste projeto já implementa a recepção de traps (`SnmpRegister`, traps v1/v2c/inform, conversão v1→v2 no mesmo formato do `Trap.ini`), e isso foi testado. Se o serviço de traps estiver instalado no PC Windows (procure em `C:\Program Files\Harris\`), copie a pasta dele. Ele deve conseguir rodar no mesmo prefixo usando esta DLL.

O instalador já cria `C:\Program Files\Harris\Vidiem\TrapService\Log` e aponta o `TrapServiceDir` para essa pasta.

Porta 162 no Linux: só o root abre portas abaixo de 1024. Duas saídas:
- `./instalar-em-wine.sh --porta-162 <pacote>` libera a partir da 162 via `sysctl` (pede sudo).
- Sem fazer nada, a DLL tenta a 162 e, se não conseguir, recua para a **10162**. Aí basta apontar os *Trap Destinations* do NetVX para a porta 10162, ou redirecionar no firewall.

Lembre também de liberar UDP/162 no `ufw`, se ele estiver ativo.

## A wsnmp32.dll livre

Código em `wsnmp32/wsnmp32.c` (C, licença MIT), escrito a partir da documentação pública da Microsoft (WinSNMP) e das RFCs 1157/1905/1908/3416.

- **Exporta a API inteira com os mesmos ordinais da DLL da Microsoft.** O `Em.exe` importa por número. Detalhe: o `.spec` do Wine tem os ordinais 106/107 (`SnmpGetRetry`/`SnmpSetRetry`) trocados. A ordem correta foi confirmada com o próprio EM, que chamou `SetTimeout(10)` e `SetRetry(4)`, os valores do cadastro.
- **Entidades, contextos (community), PDUs e varbind lists:** BER completo (INTEGER, OCTET STRING, OID, IpAddress, Counter32/64, Gauge32, TimeTicks, Opaque, NULL e as exceções v2).
- **Envio assíncrono** com retransmissão e notificação de timeout (`SNMPAPI_TL_TIMEOUT` + request-id), por mensagem de janela ou por callback (o EM usa callback).
- **Traps v1/v2c e INFORM** (com resposta), com tradução v1→v2 pela RFC 1908.

Variáveis de ambiente:

| Variável | Para que serve |
|---|---|
| `VIDIEM_SNMP_LOG=arquivo` | Log de PDUs |
| `VIDIEM_TRAP_PORT=n` | Porta de traps |
| `VIDIEM_AGENT_PORT=n` | Porta dos agentes, para usar com simuladores |

### Compilar e testar

```bash
sudo apt install gcc-mingw-w64-i686 snmpd snmp
cd wsnmp32 && make
# snmpd de teste na porta 1161 (rocommunity public / rwcommunity private)
WINEDLLOVERRIDES=wsnmp32=n wine snmptest.exe 127.0.0.1:1161 public private
```

O `snmptest.exe` carrega a DLL **por ordinal**, como o EM, e testa GET, GETNEXT, SET, timeout, callback e traps. Resultado atual: **TUDO OK**.

`test/agente_fake.py` é um agente mínimo que responde qualquer OID. Serve para ver o EM lendo valores sem um NetVX real.

## O que foi validado

- Instalação limpa a partir do `.tar.gz`, por um usuário novo, em Ubuntu 24.04 (base do Zorin 18) com Wine 9.0
- Login com usuário e senha do Linux (senha errada é recusada com o aviso do próprio Vidiem)
- Cadastro de dispositivo gravado em `5.6.0\Data\Devices`
- *Device → Open*: o EM envia GETs/GETNEXTs aos OIDs do NetVX (enterprise 11268) e trata a resposta, os erros (`noSuchName`) e o timeout ("device is not responding")
- Desinstalação com `--manter-dados`

**Ainda falta testar contra um NetVX/FlexiCoder de verdade.** Esse é o próximo passo, de preferência com `vidiem-em --debug` para guardar o log.

## Desinstalar

```bash
~/.local/share/vidiem-em/desinstalar.sh --manter-dados   # salva Data/ em ~/vidiem-dados-AAAAMMDD
```
