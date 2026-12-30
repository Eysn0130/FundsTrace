<a name="pt-br"></a>
<p align="center"><a name="zh-cn" href="film.md">🇨🇳&#160;简&#8288;体&#8288;中&#8288;文</a> &thinsp; <a name="en" href="film.en.md">🇺🇸&#160;English</a> &thinsp; <a name="ja" href="film.ja.md">🇯🇵&#160;日&#8288;本&#8288;語</a> &thinsp; <a name="fr" href="film.fr.md">🇫🇷&#160;Français</a> &thinsp; <a name="ru" href="film.ru.md">🇷🇺&#160;Русский</a> &thinsp; <strong>🇧🇷&#160;Português</strong> &thinsp; <a name="ko" href="film.ko.md">🇰🇷&#160;한&#8288;국&#8288;어</a> &thinsp; <a name="zh-tw" href="film.zh-TW.md">🇹🇼&#160;繁&#8288;體&#8288;中&#8288;文</a></p>

# Filme e demonstrações do FundsTrace

[Voltar ao FundsTrace](README.pt-BR.md) · [Guia de uso](https://fundstrace.cn/docs.html)

[Filme de apresentação](#film) · [Pagamentos](#analysis) · [Despesas](#agent) · [Acervo](#library) · [Notas](#notes) · [Rastrear](#trace) · [Grafo](#coast) · [Destino](#meeting) · [Exportar](#export) · [Cronologia](#time)

Todos os vídeos são silenciosos. As demonstrações usam dados fictícios. Algumas cenas foram editadas ou tiveram a velocidade alterada. As imagens mostram a interface em chinês com dados fictícios, a partir do código-fonte do FundsTrace 0.2.1. Confira a versão do instalador na seção Releases do GitHub.

<a name="film"></a>

## O caminho do dinheiro

[Assistir ao vídeo · 33 s](assets/panorama.mp4?raw=1) · [Imagem em tamanho real](assets/panorama.webp?raw=1) · [Descrição das cenas (VTT)](site/tracks/pt-BR/panorama.vtt?raw=1)

Escolha uma transferência em uma rede de 1.024 contas. Passe para a conta de destino e veja o que aconteceu antes e depois do crédito.

Filme sem áudio com animação 3D e gravação da interface em chinês. As transações são fictícias, a conversa com o Agent segue um roteiro e os quatro arquivos foram preparados com antecedência.

<p align="center"><a href="assets/panorama.mp4?raw=1"><img src="assets/panorama.webp" alt="Pôster do filme. Faixas de transações envolvem a janela do FundsTrace, com o grafo à esquerda e os valores recebidos na resposta do Agent à direita." width="1200"></a></p>

- `00:00` Uma faixa dourada destaca 361.279,92 CNY. A câmera recua e revela 1.202 transações fictícias e, no grafo do FundsTrace, 1.024 contas.
- `00:04` Cinco contas à esquerda pagam à Tingxiu (亭岫联运), que paga a cinco contas à direita. No painel do Agent, a pergunta é sobre os principais destinatários.
- `00:08` A resposta preparada lista os cinco destinatários. Os três primeiros receberam 1.099.814,29 CNY, ou 77,16% do total pago pela Tingxiu.
- `00:12` Ao selecionar o relatório sobre o fluxo financeiro, o documento do Word aparece na área de trabalho. A conversa continua à direita.
- `00:15` No slide 4, a largura das faixas representa o valor dos pagamentos. A planilha do Excel detalha entradas e saídas das mesmas contas.
- `00:18` O quadro separa dois grupos de pagamentos. Uma nota na Wiki local toma como referência a hora em que a Shuangting (霜亭仓储) recebeu 361.279,92 CNY.
- `00:21` O grafo de conhecimento parte das transações da Tingxiu, passa pela cronologia da Shuangting e pelo oitavo pagamento e chega ao gráfico de pagamentos acumulados na apresentação.
- `00:24` De volta ao grafo financeiro, o pagamento de 17 de abril na linha 432 é anterior ao crédito da linha 443. A seleção manual inclui esse crédito e os 11 pagamentos seguintes.
- `00:27` As linhas que apontam para os três maiores destinatários são destacadas em sequência. Juntos, eles receberam 58,65% do total pago após o crédito. A ordem das transações não comprova a origem dos recursos.
- `00:31` A luz passa sobre o ícone e o nome 循迹 FundsTrace.

<a name="analysis"></a>

## Pergunte ao Agent sem sair do grafo

[Três perguntas ao Agent · 54 s](assets/analysis.mp4?raw=1) · [Imagem em tamanho real](assets/payments.webp?raw=1) · [Descrição das cenas (VTT)](site/tracks/pt-BR/analysis.vtt?raw=1)

Passe de quem pagou para quem recebeu e agrupe os 11 pagamentos seguintes por conta. A conversa segue um roteiro. A troca de visualização é manual. O tempo do vídeo não mede a velocidade do modelo.

- `00:00` A janela aparece inteira. À esquerda, a seta azul-clara liga a Tingxiu (亭岫联运) à Shuangting (霜亭仓储). A primeira pergunta aparece à direita. A conversa segue um roteiro.
- `00:04` A Tingxiu fez pagamentos para cinco contas no período. A primeira pergunta pede ao Agent que ordene os destinatários pelo valor recebido.
- `00:07` A resposta lista Yingquan, Shuangting, Hanhe, Tanhe e Shuotang, linha por linha. Os três primeiros receberam, juntos, 1.099.814,29 CNY.
- `00:11` De 7 a 28 de abril, a Tingxiu pagou 1.425.369,34 CNY. Os três primeiros destinatários ficaram com 77,16% desse total.
- `00:16` A segunda pergunta trata da Shuangting. Todos os pagamentos ocorreram depois que a transferência da Tingxiu entrou na conta?
- `00:20` Em 17 de abril, a Shuangting pagou 50.918,16 CNY à Qinlu. Só no dia seguinte recebeu 361.279,92 CNY. As duas transações estão nas linhas 432 e 443.
- `00:24` O crédito entrou em 18 de abril às 08:26:36. Os 11 pagamentos seguintes somam 522.597,86 CNY. O pagamento da véspera fica de fora.
- `00:28` A terceira pergunta pede para agrupar os 11 pagamentos por conta de destino e listar os três maiores totais com as linhas da tabela de origem.
- `00:33` Entre as nove contas, Zhetai, Zhaodao e Shawan receberam juntas 306.487,27 CNY, ou 58,65% do total dos 11 pagamentos após o crédito.
- `00:37` A Zhetai recebeu 57.870,23 CNY e 52.988,33 CNY, num total de 110.858,56 CNY. Confira as linhas 469 e 697.
- `00:40` O cabeçalho de S-1024.csv conta como linha 1. Para saber se a Shuangting usou o dinheiro da Tingxiu nesses pagamentos, é preciso consultar outros comprovantes.
- `00:46` O grafo mostra as transações selecionadas manualmente. As linhas em azul-claro apontam para Zhetai, Zhaodao e Shawan, nessa ordem. Os dois últimos pagamentos estão nas linhas 510 e 536.
- `00:51` As três contas estão selecionadas ao mesmo tempo. À direita, os valores e os números das linhas permitem conferir as transações na tabela de origem.

As demonstrações a seguir usam outros extratos fictícios. As contas e os valores são independentes dos que aparecem no filme.

<a name="agent"></a>

## Agent · Confira as despesas no extrato

[Ver as três perguntas e respostas · 42 s](assets/conversation.mp4?raw=1) · [Imagem em tamanho real](assets/north.webp?raw=1) · [Descrição das cenas (VTT)](site/tracks/pt-BR/conversation.vtt?raw=1)

Gravação do aplicativo em chinês com dados fictícios. As três respostas seguem um roteiro e aparecem aos poucos. Os tempos exibidos não medem a velocidade do modelo.

- `00:00` À esquerda, o grafo de pagamentos. À direita, a reprodução de três perguntas e respostas preparadas antes da gravação.
- `00:04` A primeira resposta aponta dois pagamentos de frete que somam 14.291,65 CNY.
- `00:09` A linha 8 registra 12.430,86 CNY e a linha 11, 1.860,79 CNY.
- `00:14` A versão preliminar da fatura indica 14.611,65 CNY, ou 320 CNY a mais do que o valor pago.
- `00:19` A diferença equivale a duas taxas de carga e descarga. É preciso conferir as saídas e a fatura final.
- `00:26` Os registros mostram que as viagens de 22 e 27 de abril começaram depois das 22h.
- `00:31` A tarifa noturna já incluía carga e descarga nas duas viagens. A fatura final descontou 320 CNY.
- `00:36` A nota lista os anexos. A conferência cobriu só esses dois pagamentos. Outros meses e reembolsos ficaram de fora.

<a name="library"></a>

## Da citação na Wiki ao original

[Conferir a fonte · 35 s](assets/library.mp4?raw=1) · [Imagem em tamanho real](assets/library.webp?raw=1) · [Descrição das cenas (VTT)](site/tracks/pt-BR/library.vtt?raw=1)

O frete noturno inclui carga e descarga? A referência leva à tabela de preços original. A gravação mostra o leitor offline em modo de leitura, com verbetes organizados manualmente a partir de sete arquivos fictícios.

- `00:00` O leitor offline abre a nota de abril, com citações de sete documentos fictícios.
- `00:07` O grafo de conhecimento mostra os itens ligados diretamente à nota.
- `00:11` De volta à nota, um link leva às regras de cobrança do frete.
- `00:16` Selecione a cláusula sobre a tarifa noturna e os serviços de carga e descarga. O trecho original aparece à direita.
- `00:23` A tela passa do trecho à página original e amplia a cláusula.
- `00:28` Das 22h às 5h do dia seguinte, o valor de 745 CNY por viagem inclui carga e descarga.

<a name="notes"></a>

## Da saída de 22 de abril à fatura final

[Ver a nota e os três links · 24 s](assets/citations.mp4?raw=1) · [Imagem em tamanho real](assets/note-path.webp?raw=1) · [Descrição das cenas (VTT)](site/tracks/pt-BR/citations.vtt?raw=1)

Capturas da janela inteira em sequência. O programa de teste salva a nota fictícia em um arquivo separado e reabre o arquivo para conferir os links.

- `00:00` A entrega foi assinada depois da meia-noite. Qual data define a tarifa? Abra a nota de conferência dos fretes de abril.
- `00:03` Na seção sobre entregas no dia seguinte, anote que a tarifa noturna desta viagem depende do horário de saída.
- `00:06` Digite “[[跨日” e selecione a nota sugerida sobre a conferência de recibos assinados no dia seguinte.
- `00:09` Confira a prévia. O ambiente de teste salva a nota em um arquivo separado e o abre novamente. O link continua no fim do texto.
- `00:12` No grafo de conhecimento, procure a ligação entre a viagem extra de 22 de abril e o resumo da fatura final.
- `00:16` Três referências passam pelo resumo das duas viagens extras e pela nota de conferência de abril.
- `00:20` Volte ao registro da viagem. A saída foi em 22 de abril às 22h18 e o recebimento em 23 de abril à 0h26. O frete de CNY 745 e o pedágio de CNY 184,65 somam CNY 929,65.

<a name="trace"></a>

## Quais transferências formam essa ligação?

[Rastrear pelo menu de contexto · 42 s](assets/follow.mp4?raw=1) · [Imagem em tamanho real](assets/trace.webp?raw=1) · [Descrição das cenas (VTT)](site/tracks/pt-BR/follow.vtt?raw=1)

- `00:00` Clique com o botão direito na conta de destino e abra as transações.
- `00:05` A conta FT-8046 registra dois créditos e três débitos.
- `00:11` Feche o painel esquerdo. Clique com o botão direito na seta e escolha 去向 para ver as saídas.
- `00:16` A seta reúne dois pagamentos. Selecione o de 12.430,86 CNY de 7 de maio.
- `00:22` Use essa transferência como ponto de partida e volte ao grafo.
- `00:27` O destino ainda é incerto. Clique no ponto amarelo para ver os dois itens a conferir.
- `00:32` Abra a conferência do rastreamento e consulte o registro original nos detalhes.
- `00:38` O valor da linha 8 de 北仓运费.csv é igual ao de partida.

<a name="coast"></a>

## Quem pagou a esta conta e quem recebeu dela?

[Ver a organização do grafo · 27 s](assets/coast.mp4?raw=1) · [Imagem em tamanho real](assets/coast.webp?raw=1) · [Descrição das cenas (VTT)](site/tracks/pt-BR/coast.vtt?raw=1)

- `00:00` A tela exibe 128 contas fictícias e 134 conexões direcionadas.
- `00:05` Aproxime a conta 岸桥配送. Dê um clique duplo para isolar as contas com transações diretas.
- `00:10` Restam oito contas e sete conexões. Organize o fluxo de valores em camadas.
- `00:14` Quatro contas fazem pagamentos a essa conta. Ela paga a outras três.
- `00:19` Com Ctrl pressionado, selecione várias contas. Arraste o grupo.
- `00:23` A seta azul-clara mostra um pagamento de 78.473,64 CNY a 翰园物流.

<a name="meeting"></a>

## Para quem os dois destinatários pagaram?

[Ver os cinco cliques duplos · 26 s](assets/meeting.mp4?raw=1) · [Imagem em tamanho real](assets/warehouse-centre.webp?raw=1) · [Descrição das cenas (VTT)](site/tracks/pt-BR/meeting.vtt?raw=1)

- `00:00` O grafo de frete começa com 16 contas fictícias e 17 relações direcionadas. Clique duas vezes em FT-3917.
- `00:03` Ficam seis contas ao todo. Cinco delas têm transferências diretas com FT-3917. FT-3917 pagou 14.291,65 CNY a FT-8046 e 5.100,10 CNY a FT-9381. Clique duas vezes em FT-8046.
- `00:08` A tela mostra quatro contas, com FT-8046 no centro. A linha 16 registra um pagamento de 3.340,96 CNY a FT-8603 em 9 de maio. Clique duas vezes em FT-8603.
- `00:12` Duas setas chegam a FT-8603 pela esquerda. A segunda vem de FT-9381. A linha 18 registra 4.240,27 CNY em 11 de maio. Volte por essa seta.
- `00:17` Clique duas vezes em FT-9381. Agora aparecem cinco contas. No alto, à esquerda, FT-3917 também fez um pagamento para essa conta. Clique duas vezes em FT-3917.
- `00:23` Reaparecem as seis contas. Os dois destinatários pagaram a FT-8603. Só esses vínculos não provam que o dinheiro veio de FT-3917.

<a name="export"></a>

## O que entra em cada exportação?

[Comparar o conteúdo das exportações · 25 s](assets/scope.mp4?raw=1) · [Imagem em tamanho real](assets/scope.webp?raw=1) · [Descrição das cenas (VTT)](site/tracks/pt-BR/scope.vtt?raw=1)

- `00:00` Defina o fim do período como 9 de maio às 23:59:59.
- `00:05` O grafo passa a exibir 11 contas, 11 conexões e 15 transações.
- `00:10` Abra a exportação. O PNG inclui apenas a parte visível.
- `00:15` O HTML interativo e o PDF também usam a visualização atual.
- `00:20` Ao selecionar Excel, o escopo passa a incluir todas as 22 transações rastreadas nessa tela.

<a name="time"></a>

## Cronologia

[Ver em ordem cronológica · 4,4 s](assets/chronology.webp?raw=1) · [Imagem em tamanho real](assets/dates.webp?raw=1)

- `00:00` As 22 transações seguem a ordem cronológica. Cada transferência aparece quando a reprodução chega ao horário correspondente.

[Voltar ao FundsTrace](README.pt-BR.md) · [Site oficial](https://fundstrace.cn/)
