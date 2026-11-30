# Para quem é o projeto?

Se você joga MTG Arena de forma casual e quer melhorar seu desempenho, principalmente nas partidas ranqueadas, este painel é para você. Acompanhe suas vitórias e derrotas e compare seus decks para descobrir com quais você tem os melhores resultados.

## Funcionalidades

- Importação dos logs do MTG Arena sob demanda ou a cada 15 segundos.
- Histórico de partidas com resultado, formato, modalidade, deck e duração, conforme os dados disponíveis.
- Estatísticas de vitórias e derrotas, com taxa de vitória e número de partidas analisadas.
- Comparação de desempenho por deck, versão, período e tags manuais.
- Consulta de mulligans e de quem começou cada jogo, quando registrados nos logs.
- Lista parcial das cartas observadas do oponente por jogo, com quantidades mínimas confirmadas e identificação de cartas geradas ou copiadas.
- Cópia da lista de cartas do próprio deck e exportação das partidas filtradas em CSV.
- Painel local no navegador e versão HTML para consulta e filtragem sem servidor.

## Primeiro uso no Windows

1. No computador onde você joga MTG Arena, instale o [Python para Windows](https://www.python.org/downloads/windows/) se ainda não tiver a versão 3.10 ou superior.
2. No Arena, abra **Opções → Conta**, ative **Logs detalhados** e reinicie o jogo.
3. Nesta página do GitHub, clique em **Code → Download ZIP**. No Windows, clique com o botão direito no ZIP baixado e escolha **Extrair tudo**.
4. Abra a pasta extraída e dê dois cliques em **`abrir_tabela.cmd`**. O painel de desempenho abrirá no navegador.
5. Jogue uma partida até o fim. Aguarde o próximo ciclo de coleta (até 15 segundos) e consulte o histórico no painel. Ao terminar, clique em **Encerrar coleta**.

## Atalhos do Windows

Com Python 3.10 ou superior instalado, dê dois cliques no arquivo desejado na pasta do projeto.

- **`abrir_tabela.cmd`** abre o painel no navegador e inicia a coleta em segundo plano. Os logs são verificados a cada 15 segundos. Para parar, clique em **Encerrar coleta** no painel. A coleta continua se você fechar a aba.
- **`atualizar.cmd`** importa os logs disponíveis uma única vez e gera o arquivo `painel.html`. Abra esse arquivo para consultar os resultados sem iniciar um servidor.
- **`acompanhar.cmd`** mantém o coletor em execução em uma janela de terminal. Ele verifica os logs a cada 15 segundos e atualiza os arquivos de saída quando encontra novos dados. Pressione `Ctrl+C` nessa janela para encerrar a coleta.

## Catálogo local do MTGJSON

Execute **`atualizar_catalogo.cmd`** para baixar o catálogo completo de cartas e coleções em **`dados/mtgjson/AllPrintings.sqlite`**. Execute o mesmo atalho para verificar atualizações. Ele compara o SHA-256 da cópia local com o oficial e só substitui o catálogo após validar o novo arquivo. Se o arquivo estiver em uso e o Windows bloquear a troca, feche a consulta e execute o atalho novamente.

O catálogo é opcional e independente de `desempenho.sqlite`. Para consultar os dois na mesma conexão, abra o banco de desempenho a partir da raiz do projeto e execute:

```sql
ATTACH DATABASE 'dados/mtgjson/AllPrintings.sqlite' AS mtgjson;
SELECT name FROM mtgjson.sets LIMIT 10;
```

## 🤝 Contribua com o projeto

Corrigiu um bug, criou uma estatística para o painel ou deixou uma instrução mais clara? Sua contribuição é bem-vinda! Faça um fork do projeto, envie sua alteração para uma branch do seu fork e [abra um pull request](https://github.com/leo-tavares/mtg-arena-desempenho/compare). Na descrição, conte o que mudou e como conferir o resultado. 🎴
