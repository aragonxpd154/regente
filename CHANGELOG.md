# Histórico de versões

<p align="center">
  <img src="https://raw.githubusercontent.com/aragonxpd154/regente/main/assets/linha-do-tempo.png" alt="Linha do tempo: 0.1.0 Vidiem Linux, 0.2.0 cross-conexões, 1.0.0 Regente" width="100%">
</p>

Legenda: ![novo](https://img.shields.io/badge/-novo-4F46E5) recurso novo · ![melhoria](https://img.shields.io/badge/-melhoria-0EA5E9) mudança em algo que já existia · ![correção](https://img.shields.io/badge/-corre%C3%A7%C3%A3o-F59E0B) defeito corrigido

## 1.0.0 - 2026-11-13

**Regente.** O projeto ganha nome próprio, logo e pacote para o Zorin OS, e passa a abrir os backups do Vidiem EM.

<img src="https://raw.githubusercontent.com/aragonxpd154/regente/main/assets/tela-backup.png" alt="Backup .vr comparado com o equipamento" width="100%">

- ![novo](https://img.shields.io/badge/-novo-4F46E5) **Abrir backups `.vr`** do Vidiem EM como equipamento virtual somente leitura: chassi, cross-conexões, status e configuração navegáveis como no equipamento. Aba **Fora da MIB** com as linhas que a MIB não descreve.
- ![novo](https://img.shields.io/badge/-novo-4F46E5) **Comparar com equipamento**: lista o que mudou entre o backup e o chassi; as diferenças escolhidas viram alterações pendentes e são gravadas com a confirmação de sempre.
- ![novo](https://img.shields.io/badge/-novo-4F46E5) **Salvar backup (.vr)** de um equipamento, no formato do EM.
- ![novo](https://img.shields.io/badge/-novo-4F46E5) Duplo clique num `.vr` abre no Regente (tipo de arquivo registrado no sistema); `Ctrl+O` abre o seletor.
- ![novo](https://img.shields.io/badge/-novo-4F46E5) **Importação da MIB na primeira execução**: o Regente pede o zip do firmware do NetVX e acha sozinho se estiver em Downloads. Menu para importar MIB, catálogo de traps e dispositivos do EM; comandos `regente importar-mib` e `regente importar-catalogo`.
- ![novo](https://img.shields.io/badge/-novo-4F46E5) Pacote **`.deb`** e **instalador `.run`** com as dependências GTK4/libadwaita dentro; ícone e atalho no menu de aplicativos; metadados para a loja de aplicativos.
- ![novo](https://img.shields.io/badge/-novo-4F46E5) Campo **porta SNMP** no cadastro do equipamento.
- ![melhoria](https://img.shields.io/badge/-melhoria-0EA5E9) Quem usava o Vidiem Linux 0.x mantém equipamentos, eventos e MIB (copiados de `~/.config/vidiem-linux`).
- ![melhoria](https://img.shields.io/badge/-melhoria-0EA5E9) Script `porta-162.sh` para receber traps na porta padrão sem rodar como root.
- ![melhoria](https://img.shields.io/badge/-melhoria-0EA5E9) Testes automáticos com MIB sintética e GitHub Actions (testes a cada push, Release a cada tag).

## 0.2.0 - 2026-11

**Cross-conexões.**

<img src="https://raw.githubusercontent.com/aragonxpd154/regente/main/assets/tela-conexoes.png" alt="Cross-conexão criada arrastando a origem até o destino" width="100%">

- ![novo](https://img.shields.io/badge/-novo-4F46E5) Aba **Conexões** com origens, conexões e destinos lado a lado.
- ![novo](https://img.shields.io/badge/-novo-4F46E5) Criar conexão **arrastando a origem até o destino**, com aviso na hora se o par não é aceito.
- ![novo](https://img.shields.io/badge/-novo-4F46E5) Assistente para destino ocupado: substituir, **reserva revertiva** ou **secundária**.
- ![novo](https://img.shields.io/badge/-novo-4F46E5) Renomear, ativar/desativar, **failover**, **failback** e apagar pelo menu da conexão; desfazer antes de gravar.
- ![melhoria](https://img.shields.io/badge/-melhoria-0EA5E9) Gravação com *rollback*: se a criação falha no meio, a linha é apagada.

## 0.1.0 - 2026-11

**Vidiem Linux.** Primeira versão: o EM original no Wine e o começo da reescrita nativa.

<img src="https://raw.githubusercontent.com/aragonxpd154/regente/main/assets/tela-chassi.png" alt="Chassi do NetVX" width="100%">

- ![novo](https://img.shields.io/badge/-novo-4F46E5) **Vidiem EM 5.6.0 no Wine** com SNMP funcionando: WinSNMP livre (`wsnmp32.dll`) e login pelo usuário do Linux (em [`extras/em-wine`](extras/em-wine)).
- ![novo](https://img.shields.io/badge/-novo-4F46E5) App nativo em GTK4/libadwaita: painel, chassi com módulos e LEDs, alarmes ativos e histórico.
- ![novo](https://img.shields.io/badge/-novo-4F46E5) Receptor de traps (162 ou 10162) com o catálogo do EM: severidade, mensagem, ajuda e reconhecimento automático; notificações na área de trabalho.
- ![novo](https://img.shields.io/badge/-novo-4F46E5) Status, configuração e utilitários montados da MIB do NetVX, com edição em modo protegido e confirmação.
- ![novo](https://img.shields.io/badge/-novo-4F46E5) Explorador SNMP, importação dos dispositivos do EM e simulador de NetVX.
