<p align="center">
  <img src="assets/banner.png" alt="Regente: gerência de NetVX e FlexiCoder no Linux" width="100%">
</p>

<p align="center">
  <img src="https://img.shields.io/badge/vers%C3%A3o-1.0.0-4F46E5" alt="Versão 1.0.0">
  <img src="https://img.shields.io/badge/Zorin%20OS-18-15A6F0?logo=zorin&logoColor=white" alt="Zorin OS 18">
  <img src="https://img.shields.io/badge/Linux-Ubuntu%2024.04%20%7C%20Debian-4F46E5?logo=linux&logoColor=white" alt="Linux">
  <img src="https://img.shields.io/badge/GTK4-libadwaita%201.5-818CF8?logo=gnome&logoColor=white" alt="GTK4 + libadwaita">
  <img src="https://img.shields.io/badge/Python-3.10%2B-FBBF24?logo=python&logoColor=black" alt="Python 3.10+">
  <img src="https://img.shields.io/badge/SNMP-v1%20%7C%20v2c-A78BFA" alt="SNMP v1/v2c">
  <img src="https://img.shields.io/badge/licen%C3%A7a-MIT-9FB7C2" alt="MIT">
</p>

**Regente** é um gerenciador nativo para Linux dos chassis **NetVX** e **FlexiCoder** (encoders, decoders, multiplexadores e interfaces ATM/IP usados em contribuição e distribuição de vídeo). Mostra o chassi, faz **cross-conexões arrastando a origem até o destino**, recebe as **traps** com severidade e histórico, e **abre os backups `.vr` do Vidiem EM**, compara com o equipamento e restaura as diferenças.

O Regente nasceu de um problema prático. O gerenciador original desses equipamentos é o Vidiem Element Manager, um programa de Windows que parou no tempo. Num notebook com Zorin OS ele até abre no Wine, mas não conversa com nenhum equipamento: a WinSNMP do Wine é vazia e o login depende de NTLM. A primeira etapa foi fazê-lo funcionar no Wine (ainda está em [`extras/em-wine`](extras/em-wine)). Depois veio a reescrita completa: um programa nativo em GTK4 que fala SNMP direto com o chassi e monta as telas a partir da **MIB do NetVX**.

<p align="center">
  <img src="assets/tela-painel.png" alt="Painel do Regente com três chassis" width="100%"><br>
  <sub>Painel com três chassis (simulados) respondendo e os alarmes recebidos por trap.</sub>
</p>

<p align="center">
  <a href="#instalação">Instalação</a> · <a href="#arquivos-dos-fabricantes">Arquivos dos fabricantes</a> · <a href="#uso">Uso</a> · <a href="#problemas-comuns">Problemas comuns</a> · <a href="#desenvolvimento">Desenvolvimento</a> · <a href="CHANGELOG.md">Histórico</a>
</p>

## O que ele faz

### Chassi

Cada equipamento abre numa página com o chassi: os módulos de cada slot, tipo, estado, os cinco LEDs, número de série e firmware, mais os LEDs gerais (Sistema, Módulo, Entrada, Alarme). Um módulo em falha fica com a borda vermelha e a descrição da falha.

<p align="center"><img src="assets/tela-chassi.png" alt="Chassi do NetVX com os módulos de cada slot" width="100%"></p>

As abas **Status**, **Configuração** e **Utilitários** são geradas da MIB: todos os grupos e tabelas aparecem com nomes legíveis, enums traduzidos e unidades. O **Explorador** faz *walk* em qualquer ramo, inclusive de MIBs de outros fabricantes.

### Cross-conexões

A aba **Conexões** mostra as origens à esquerda, as conexões no meio e os destinos à direita. Para criar uma conexão, **arraste a origem e solte no destino**. O Regente confere o par antes (tipo compatível, destino já ocupado, limite de 8 por origem) e mostra se o destino aceita ou não.

<p align="center"><img src="assets/tela-conexoes.png" alt="Cross-conexão nova pendente, criada arrastando a origem até o destino" width="100%"></p>

- conexão **principal**, **reserva revertiva** ou **secundária** (o assistente pergunta quando o destino já tem dono);
- **renomear**, **ativar/desativar**, **failover** e **failback** pelo menu de cada conexão;
- tudo fica **pendente** (com desfazer) até você clicar em **Gravar no equipamento** e confirmar a lista do que vai mudar.

### Alarmes

O Regente recebe as traps dos equipamentos (porta 162, ou 10162 se a 162 não estiver liberada), traduz com a MIB e, se você importar, com o catálogo de traps do Vidiem EM: mensagem, severidade, página de ajuda e **reconhecimento automático** (a trap de *clear* encerra o alarme correspondente). Há lista de alarmes ativos, histórico com filtro e exportação CSV, e notificação na área de trabalho a partir da severidade que você escolher.

<p align="center"><img src="assets/tela-alarmes.png" alt="Lista de alarmes ativos" width="100%"></p>

Além das traps, cada consulta lê a tabela de alarmes atuais do próprio chassi, então o painel mostra o que está ativo mesmo que alguma trap tenha se perdido.

### Backups `.vr` do Vidiem EM

O Regente abre os backups de configuração gerados pelo Vidiem EM (**menu ☰ › Abrir backup .vr…**, `Ctrl+O`, ou duplo clique no arquivo no gerenciador de arquivos).

O backup vira um **equipamento virtual somente leitura**: dá para navegar no chassi, nas cross-conexões e em toda a configuração como se fosse o equipamento, sem risco de gravar nada. As linhas que não existem na MIB importada (instruções internas do EM, histórico de alarmes, campos de firmwares mais novos) ficam na aba **Fora da MIB**.

<p align="center"><img src="assets/tela-backup.png" alt="Comparação de um backup .vr com o equipamento" width="100%"></p>

**Comparar com equipamento…** lê no chassi escolhido cada parâmetro do backup e lista o que está diferente (valor atual → valor do backup). As diferenças marcadas viram **alterações pendentes** na página do equipamento, e a gravação segue o caminho normal: modo edição ligado, lista conferida, confirmação. Cross-conexões e a criação de linhas de tabela ficam de fora da restauração automática (use a aba Conexões).

No sentido contrário, **⋮ › Salvar backup (.vr)…** lê o equipamento e grava um `.vr` no mesmo formato do Vidiem EM (cabeçalho, ordem das linhas, unidades em Mb/s e MHz, nomes curtos dos enums). Num backup real de 9.600 linhas, das 7.977 que a MIB descreve, 7.891 (98,9 %) voltam idênticas depois de abrir o backup, ler e gravar de novo.

## Instalação

Precisa do Zorin OS 18, Ubuntu 24.04 ou mais novo (GTK 4.14 e libadwaita 1.5).

### Opção 1: instalador completo (`.run`, com as dependências dentro)

Baixe o `regente-<versão>-instalador.run` na página de [Releases](../../releases) e rode **sem sudo** (a senha é pedida só na hora de instalar):

```bash
sh regente-1.0.0-instalador.run
```

Ele traz o Regente e as bibliotecas GTK4/libadwaita (só usa a internet se faltar alguma outra dependência), coloca o **Regente com o ícone no menu de aplicativos**, associa os arquivos `.vr` e, se o zip do firmware do NetVX estiver em Downloads, já importa a MIB.

### Opção 2: pacote `.deb`

```bash
sudo apt install ./regente_1.0.0_all.deb
```

### Opção 3: a partir do código

```bash
git clone https://github.com/aragonxpd154/regente.git
cd regente
./instalar.sh --mib ~/Downloads/NetVx_Firmware_V8_4_7.zip
```

### Opção 4: sem instalar

```bash
git clone https://github.com/aragonxpd154/regente.git
cd regente
./regente.sh
```

### Traps na porta 162

Os NetVX mandam traps para a porta 162, que no Linux só o root pode abrir. Sem configurar nada, o Regente escuta na **10162** (aponte o *Trap Destination* do NetVX para ela). Para usar a 162:

```bash
sudo /usr/lib/regente/porta-162.sh            # liga
sudo /usr/lib/regente/porta-162.sh desligar   # volta ao padrão
```

## Arquivos dos fabricantes

A MIB do NetVX, o catálogo de traps e os manuais pertencem à Harris/Imagine e **não fazem parte deste repositório**. O Regente usa os que você já tem:

| Arquivo | De onde vem | Como importar |
|---|---|---|
| **MIB do NetVX** (`vr.mib` + `aastra.mib`), obrigatória | zip do firmware do NetVX (`NetVx_Firmware_V8_x.zip`) | na primeira vez que o Regente abre, ele pede o zip (e acha sozinho se estiver em Downloads); ou **☰ › Importar MIB do NetVX…**; ou `regente importar-mib arquivo.zip` |
| **Catálogo de traps** (`Trap.ini` + páginas de ajuda), opcional | pacote/instalação do Vidiem EM | **☰ › Importar catálogo de traps…** (acha o EM no Wine sozinho); ou `regente importar-catalogo pacote-do-EM.tar.gz` |
| **Lista de equipamentos**, opcional | pasta `Data/Devices` do Vidiem EM | **☰ › Importar dispositivos do Vidiem EM…** |

Os arquivos ficam em `~/.local/share/regente/`. Sem o catálogo, as traps aparecem com a descrição da MIB e severidade estimada.

## Uso

1. Abra o **Regente** pelo menu de aplicativos e importe a MIB quando ele pedir.
2. Cadastre os chassis no **+** (IP, communities de leitura e de escrita, SNMP v1 ou v2c, porta) ou importe a lista do Vidiem EM.
3. Clique num equipamento para ver chassi, conexões, alarmes e configuração.
4. Para mudar alguma coisa, ligue o **Modo edição**. As mudanças ficam pendentes na barra inferior até **Gravar no equipamento**, que mostra tudo o que vai ser gravado e pede confirmação.

### Linha de comando

| Comando | Para quê |
|---|---|
| `regente` | abre o programa |
| `regente arquivo.vr` | abre o programa já com o backup |
| `regente --abrir-backup` | abre o programa e o seletor de backup |
| `regente importar-mib NetVx_Firmware.zip` | importa a MIB (zip, pasta ou `vr.mib`) |
| `regente importar-catalogo [pacote-do-EM.tar.gz]` | importa o catálogo de traps (sem argumento: procura o EM no Wine) |
| `regente simulador --porta 1161 --nome "NetVX Teste"` | sobe um NetVX simulado, a partir da MIB importada |
| `regente --versao` | mostra a versão |

### Segurança na operação

- Nada é gravado sem o **Modo edição** ligado e sem a confirmação com a lista das mudanças.
- Backups abertos são **somente leitura**: o equipamento virtual recusa qualquer escrita.
- Cross-conexão com erro no meio da gravação é desfeita (a linha criada é apagada).

## Problemas comuns

| Sintoma | Solução |
|---|---|
| Nenhuma trap chega | aponte o *Trap Destination* do NetVX para a porta 10162 ou [libere a 162](#traps-na-porta-162) |
| Os alarmes aparecem sem severidade certa e sem ajuda | importe o [catálogo de traps](#arquivos-dos-fabricantes) do Vidiem EM |
| Os campos de configuração não deixam editar | ligue o **Modo edição** na página do equipamento |
| Um backup `.vr` não aceita alteração | backup aberto é somente leitura; use **Comparar com equipamento…** para levar as diferenças ao chassi |

## Desenvolvimento

### Testes

```bash
python3 -m unittest discover -s tests -v
```

Os testes usam uma MIB sintética ([`tests/dados/teste.mib`](tests/dados/teste.mib)), sem nada do fabricante: protocolo SNMP (BER), leitura da MIB, leitura/escrita de `.vr`, equipamento virtual somente leitura, comparação e importação da MIB.

Para testar a interface sem equipamento de verdade, use o simulador (precisa da MIB importada). Ele monta um chassi com encoders, decoders, multiplexador e ATM, responde GET/SET e manda traps:

```bash
regente simulador --porta 1161 --nome "NetVX Estúdio" --traps-para 127.0.0.1:10162 --intervalo 10
```

Depois cadastre no **+** o IP `127.0.0.1` com a porta SNMP 1161 e a community de escrita `private`.

### Gerar os pacotes

```bash
packaging/build-deb.sh          # dist/regente_<versão>_all.deb e .sha256
packaging/pacote-offline.sh     # dist/regente-<versão>-instalador.run, com as dependências dentro
```

`pacote-offline.sh --mib <zip> --catalogo <pacote-do-EM>` gera um `-interno-instalador.run` que já leva a MIB e o catálogo. Esse arquivo contém material da Harris/Imagine: serve só para a sua equipe e **não pode ser publicado**.

### Publicar uma versão nova

1. Altere `__version__` em `regente/__init__.py` e escreva a seção da versão no [`CHANGELOG.md`](CHANGELOG.md).
2. Faça o commit e crie a tag:

```bash
git commit -am "Regente 1.0.1"
git tag v1.0.1
git push origin main v1.0.1
```

O GitHub Actions roda os testes, gera o `.deb` e o instalador `.run` e cria a Release com os SHA-256.

### Estrutura

```text
regente/
├── regente/
│   ├── app.py             janela, barra lateral, preferências, importações
│   ├── ui_equipamento.py  página do equipamento: chassi, alarmes, navegador da MIB, explorador
│   ├── ui_conexoes.py     cross-conexões por arrastar e soltar, assistente
│   ├── ui_backup.py       abrir, salvar e comparar backups .vr
│   ├── ui_paginas.py      painel, alarmes ativos e histórico
│   ├── backup_vr.py       formato .vr do Vidiem EM ⇄ objetos da MIB
│   ├── vr_templates.json  forma das chaves do .vr (sem valores)
│   ├── conexoes.py        modelo das cross-conexões (RowState, papéis, failover)
│   ├── nucleo.py          consultas periódicas, receptor de traps, estados
│   ├── dados.py           configuração, cadastro, catálogo de traps, banco de eventos
│   ├── smi.py             leitor de MIB SMIv2
│   ├── snmp.py            SNMP v1/v2c (BER, cliente, traps)
│   ├── importar.py        importação da MIB e do catálogo
│   └── simulador.py       NetVX simulado a partir da MIB
├── tests/                 testes com MIB sintética
├── packaging/             .deb, instalador .run, atalho, ícones, tipo de arquivo .vr
├── extras/em-wine/        o Vidiem EM original rodando no Wine (WinSNMP livre + login)
└── assets/                logo, banner, prints
```

## Histórico

<p align="center"><img src="assets/linha-do-tempo.png" alt="Linha do tempo das versões" width="100%"></p>

As mudanças de cada versão estão no [`CHANGELOG.md`](CHANGELOG.md).

## Marcas e licença

NetVX, FlexiCoder, VideoRunner e Vidiem são marcas de seus donos (Harris Corporation / Imagine Communications). O Regente é um projeto independente, sem vínculo com esses fabricantes, e não inclui arquivos deles (veja o [`NOTICE`](NOTICE)).

Código sob a licença [MIT](LICENSE).

<p align="center">
  <img src="assets/obellab.png" alt="ObelLab: radiodifusão, redes e eletrônica" width="340"><br>
  <sub>© 2026 <a href="https://github.com/aragonxpd154">Marcos Santos</a> · ObelLab</sub>
</p>
