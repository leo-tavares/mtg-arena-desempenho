# Meu desempenho · MTG Arena

Painel local para acompanhar partidas do MTG Arena, comparar decks e consultar estatísticas de vitórias e derrotas. Os dados são obtidos dos logs do jogo e armazenados no computador do usuário.

## Recursos

- Histórico de partidas, resultados, formato, modalidade e duração, quando disponíveis.
- Comparação por deck, versão, período e tags manuais; taxa de vitória com tamanho da amostra.
- Detalhes de jogos, mulligans e quem começou, quando identificados nos logs.
- Cartas **observadas** dos oponentes, marcadas como lista parcial, por jogo. Quantidades são mínimos comprovados; cartas geradas ou copiadas aparecem separadas.
- Cópia da decklist própria e extrato filtrado com exportação CSV.
- Painel local e cópia HTML para consulta sem servidor.

Os snapshots de classificação informados pelo Arena ficam separados dos resultados detalhados. Partidas antigas ou com dados incompletos podem aparecer sem resultado ou sem deck. O aplicativo não reconstrói cartas desconhecidas do adversário.

## Requisitos

- Windows e MTG Arena instalado.
- Python 3.10 ou superior, disponível pelo comando `py -3` ou `python`. O aplicativo usa somente a biblioteca padrão do Python.
- Logs detalhados ativados em **Opções → Conta** no Arena. Reinicie o jogo depois de mudar essa opção.

## Iniciar

1. Baixe ou clone o projeto e extraia os arquivos, se necessário.
2. Execute **abrir_tabela.cmd**. O navegador abrirá o painel local; a coleta verifica os arquivos a cada 15 segundos.
3. Use **Encerrar coleta** na barra lateral para parar o servidor. Fechar a aba do navegador não encerra a coleta.

O endereço padrão é `http://127.0.0.1:8765`. Se estiver ocupado, o aplicativo tenta as próximas portas e grava a escolhida em `painel-url.txt`. O servidor fica acessível apenas ao próprio computador.

Os atalhos **atualizar.cmd** e **acompanhar.cmd** executam, respectivamente, uma importação única ou o coletor contínuo em uma janela. Na janela do coletor, use Ctrl+C para encerrá-lo.

## Localização do jogo

Os logs pessoais `Player.log` e `Player-prev.log` são procurados na pasta padrão do perfil do Windows. Para o catálogo de cartas e os logs de instalação, o aplicativo procura os locais padrão da Steam e da instalação do jogo. Bibliotecas Steam em outras unidades podem exigir configuração manual.

Para definir caminhos diferentes, crie um arquivo **config_local.cmd** na pasta do projeto, com as linhas necessárias:

```bat
@echo off
set "MTGA_INSTALL_DIR=D:\Jogos\MTGA"
rem Opcional: pasta que contém Player.log e Player-prev.log.
set "MTGA_LOG_DIR=D:\MeusLogsDoArena"
```

`MTGA_INSTALL_DIR` deve apontar para a pasta que contém `MTGA_Data`. Remova a linha de `MTGA_LOG_DIR` se usar a pasta padrão dos logs. Essas configurações são carregadas pelos atalhos `.cmd`; para iniciar diretamente pelo terminal, defina as variáveis de ambiente antes de executar o Python. O arquivo local é ignorado pelo Git.

Sem o catálogo, os IDs de cartas podem aparecer sem nomes e alguns detalhes de identificação ficam limitados. Dados já capturados não são preenchidos por estimativa.

## Seus dados e privacidade

O aplicativo não exige conta própria nem envia partidas a um serviço externo. A base `desempenho.sqlite`, os logs, o HTML e os arquivos `partidas.json` e `resumo.json` podem conter nomes, identificadores e histórico de jogo. Não os compartilhe sem revisá-los. O `.gitignore` ajuda a evitar incluí-los no repositório; arquivos já adicionados ao Git exigem remoção explícita do rastreamento.

Para uma exportação única, execute `atualizar.cmd` e abra `painel.html`. A consulta estática permite navegar, filtrar, copiar listas e gerar extratos, mas não edita tags nem inicia a coleta.

## Desenvolvimento e testes

```powershell
python -m unittest discover -s tests -v
```

Para incluir os testes HTTP locais:

```powershell
$env:MTG_TEST_HTTP = '1'
python -m unittest discover -s tests -v
```

Se o comando `python` não estiver disponível, use `py -3` no lugar dele. Os testes usam bases e eventos sintéticos em diretórios temporários. O teste da interface requer Node.js 20 ou superior e é ignorado quando o comando `node` não está disponível. Node.js não é necessário para usar o aplicativo. O código principal está em `tracker.py` (importação), `telemetry.py` (contexto e decks), `opponent.py` (cartas observadas), `analytics.py` (consultas), `server.py` (servidor) e `app.html`/`app.css`/`app.js` (interface).

## Licença e marca

O código deste projeto está sob a [licença MIT](LICENSE). Magic: The Gathering e MTG Arena são marcas de seus respectivos titulares. Este projeto independente não é um produto oficial e não é afiliado à Wizards of the Coast.
