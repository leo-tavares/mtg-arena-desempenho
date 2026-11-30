# Funcionalidades

- Importação dos logs do MTG Arena sob demanda ou a cada 15 segundos.
- Histórico de partidas com resultado, formato, modalidade, deck e duração, conforme os dados disponíveis.
- Estatísticas de vitórias e derrotas, com taxa de vitória e número de partidas analisadas.
- Comparação de desempenho por deck, versão, período e tags manuais.
- Consulta de mulligans e de quem começou cada jogo, quando registrados nos logs.
- Lista parcial das cartas observadas do oponente por jogo, com quantidades mínimas confirmadas e identificação de cartas geradas ou copiadas.
- Cópia da lista de cartas do próprio deck e exportação das partidas filtradas em CSV.
- Painel local no navegador e versão HTML para consulta e filtragem sem servidor.

## Atalhos do Windows

Com Python 3.10 ou superior instalado, dê dois cliques no arquivo desejado na pasta do projeto.

- **`abrir_tabela.cmd`** abre o painel no navegador e inicia a coleta em segundo plano. Os logs são verificados a cada 15 segundos. Para parar, clique em **Encerrar coleta** no painel. A coleta continua se você fechar a aba.
- **`atualizar.cmd`** importa os logs disponíveis uma única vez e gera o arquivo `painel.html`. Abra esse arquivo para consultar os resultados sem iniciar um servidor.
- **`acompanhar.cmd`** mantém o coletor em execução em uma janela de terminal. Ele verifica os logs a cada 15 segundos e atualiza os arquivos de saída quando encontra novos dados. Pressione `Ctrl+C` nessa janela para encerrar a coleta.
