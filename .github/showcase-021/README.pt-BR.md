<p align="center"><a href="../README.md">🇨🇳&#160;简&#8288;体&#8288;中&#8288;文</a> &thinsp;<a href="README.en.md">🇺🇸&#160;English</a> &thinsp;<a href="README.ja.md">🇯🇵&#160;日&#8288;本&#8288;語</a> &thinsp;<a href="README.fr.md">🇫🇷&#160;Français</a> &thinsp;<a href="README.ru.md">🇷🇺&#160;Русский</a> &thinsp;<strong>🇧🇷&#160;Português</strong> &thinsp;<a href="README.ko.md">🇰🇷&#160;한&#8288;국&#8288;어</a> &thinsp;<a href="README.zh-TW.md">🇹🇼&#160;繁&#8288;體&#8288;中&#8288;文</a></p>

<h1 align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="assets/title-dark.webp"><img src="assets/title.webp" width="1200" alt="循迹 FundsTrace"></picture></h1>

<p align="center"><strong>Análise de transações e rastreamento do fluxo financeiro</strong><br>Reúna extratos de várias fontes em um único grafo no seu PC. Pergunte ao Agent e siga as conexões até os lançamentos originais.</p>

<p align="center"><a href="https://fundstrace.cn/"><strong>Site</strong></a> · <a href="https://fundstrace.cn/download.html"><strong>Windows</strong></a> · <a href="https://fundstrace.cn/docs.html"><strong>Guia</strong></a> · <a href="assets/panorama.mp4?raw=1"><strong>Filme</strong></a></p>

<p align="center"><a href="assets/payments.webp"><picture><source media="(prefers-reduced-motion: no-preference)" srcset="assets/payments-motion.webp"><img src="assets/payments.webp" alt="Janela completa do FundsTrace. Cinco setas chegam à Tingxiu e outras cinco saem dela. À direita, o Agent lista o valor e a participação de cada conta de destino." width="1200"></picture></a></p>

<p align="center"><sub>Interface em chinês · Transações fictícias · Conversa roteirizada com o Agent<br><a href="assets/payments.webp?raw=1">Ver&nbsp;a&nbsp;janela&nbsp;inteira</a> &ensp; <a href="assets/payments-motion.webp?raw=1">Ver&nbsp;animação</a> &ensp; <a href="assets/analysis.mp4?raw=1">Três&nbsp;perguntas&nbsp;ao&nbsp;Agent&nbsp;·&nbsp;54&nbsp;s</a> &ensp; <a href="film.pt-BR.md#analysis">Descrição&nbsp;das&nbsp;cenas</a></sub></p>

## O caminho do dinheiro

Escolha uma transferência em uma rede de 1.024 contas. Passe para a conta de destino e veja o que aconteceu antes e depois do crédito.

<p align="center"><a href="assets/panorama.mp4?raw=1"><img src="assets/opening.webp" alt="Cena de abertura. Uma faixa dourada destaca 361.279,92 CNY entre várias transações fictícias." width="1200"></a></p>

<p align="center"><sub><a href="assets/panorama.mp4?raw=1">Assistir&nbsp;ao&nbsp;vídeo&nbsp;·&nbsp;33&nbsp;s</a> &ensp; <a href="film.pt-BR.md#film">Descrição&nbsp;das&nbsp;cenas</a> &ensp; <a href="site/tracks/pt-BR/panorama.vtt?raw=1">WebVTT</a><br>Filme sem áudio com animação 3D e gravação da interface em chinês. As transações são fictícias, a conversa com o Agent segue um roteiro e os quatro arquivos foram preparados com antecedência.</sub></p>

## Pergunte ao Agent sem sair do grafo

**Quais contas receberam mais?** A Tingxiu fez pagamentos para cinco contas. As três primeiras receberam 1.099.814,29 CNY, ou 77,16% do total pago.

Em 18 de abril, a Shuangting recebeu 361.279,92 CNY da Tingxiu. Em seguida, fez 11 pagamentos para nove contas, num total de 522.597,86 CNY.

<p align="center"><a href="assets/recipients.webp"><picture><source media="(prefers-reduced-motion: no-preference)" srcset="assets/recipients-motion.webp"><img src="assets/recipients.webp" alt="A Shuangting fica no centro. Uma seta vem da esquerda e nove apontam para as contas de destino. À direita aparecem os três maiores totais e as linhas de origem." width="1200"></picture></a></p>

<p align="center"><sub>As três primeiras contas receberam 306.487,27 CNY, ou 58,65% do total pago após o crédito. As conexões foram selecionadas manualmente.<br><a href="assets/recipients.webp?raw=1">Imagem&nbsp;em&nbsp;tamanho&nbsp;real</a> &ensp; <a href="assets/recipients-motion.webp?raw=1">Ver&nbsp;animação</a> &ensp; <a href="assets/analysis.mp4?raw=1">Três&nbsp;perguntas&nbsp;ao&nbsp;Agent&nbsp;·&nbsp;54&nbsp;s</a></sub></p>

**Maior pagamento ou maior total por conta?** A Zhaodao recebeu o maior pagamento individual, de 99.056,67 CNY. Ao somar por conta, a Zhetai passa para o primeiro lugar, com duas transferências que totalizam 110.858,56 CNY.

A seta sai da conta de origem e aponta para a conta de destino. Selecione a seta e pressione Enter para ver a quantidade, o total e cada transferência ao lado do grafo. Em “追踪核对”, abra “明细” para conferir o nome do arquivo, o número da linha e os valores originais.

<p align="center"><a href="samples/S-1024.csv?raw=1">Extrato&nbsp;·&nbsp;1.202&nbsp;transações</a> &emsp; <a href="samples/selected.csv?raw=1">Recorte&nbsp;·&nbsp;23&nbsp;transações</a> &emsp; <a href="samples/chronology.md">Notas&nbsp;cronológicas</a></p>

<details>
<summary>Confira as linhas no extrato original</summary>

Os dois arquivos usam CNY. O recorte mantém os números das linhas originais na primeira coluna e lista a transferência entre as duas contas uma única vez.

Procure TW-0418-65446 em S-1024.csv. Contando o cabeçalho como linha 1, o crédito está na linha 443. O pagamento da linha 432 ocorreu na véspera e fica fora da soma.

A linha 443 mostra uma saída (支出) da conta da Tingxiu (亭岫联运). Para a Shuangting (霜亭仓储), a mesma transferência é uma entrada.

Some os 57.870,23 CNY da linha 469 aos 52.988,33 CNY da linha 697 para conferir o total recebido pela Zhetai (柘台包装).

<p align="center"><a href="assets/folio/07.webp?raw=1"><img src="assets/folio/07.webp" alt="A Zhaodao recebeu o maior pagamento individual. Com dois pagamentos, a Zhetai teve o maior total por conta." width="1200"></a></p>

<p align="center"><sub><a href="assets/folio/07.webp?raw=1">Comparar os dois rankings</a></sub></p>

</details>

A ordem das transações ajuda a definir quais pagamentos examinar. Para saber se foram feitos com o valor recebido, é preciso consultar outros comprovantes.

<details>
<summary>Encontre a mesma transferência entre 1.024 contas</summary>

<p align="center"><a href="assets/field.webp?raw=1"><img src="assets/field.webp" alt="O FundsTrace distribui 1.024 contas de uma rede logística fictícia em círculos concêntricos." width="1200"></a></p>

<p align="center"><sub>1.202 transações · 1.024 contas · 1.065 pares de origem e destino</sub></p>

<p align="center"><a href="assets/junction.webp?raw=1"><img src="assets/junction.webp" alt="No centro, 亭岫联运 recebe de cinco contas à esquerda e paga a cinco contas à direita." width="1200"></a></p>

<p align="center"><sub>Siga a seta no alto à direita. A 亭岫联运 pagou 361.279,92 CNY à 霜亭仓储. Ao centralizar a 霜亭仓储, você vê a mesma transferência chegando pela esquerda.<br><a href="assets/relay.webp?raw=1">Ver a transferência do lado de quem recebeu</a></sub></p>

</details>

Com o grafo à vista, peça ao Agent que encontre movimentações de um dia, confira um valor ou localize o registro de origem.

O modelo escolhe a consulta. O programa calcula os valores. Só modelos locais autorizados a ler o caso inteiro podem usar as ferramentas de consulta do espaço de análise. A busca pode incluir transações fora do grafo.

> Por padrão, o Agent tem permissões completas, inclusive para acessar arquivos locais e a rede. Modelos externos, plugins e serviços MCP podem transmitir conteúdo para fora do computador. Confira as permissões, os destinatários e os dados envolvidos antes de ativá-los.

<p><a href="../../docs/case-database-tools.md">Permissões de consulta ao caso</a> &nbsp;·&nbsp; <a href="../../desktop/harness/policy/README.md">Permissões do Agent</a></p>

## Do grafo ao relatório de análise

O relatório fundamenta as conclusões. Os slides comparam os rankings, a pasta de trabalho detalha os cálculos e o quadro mostra as relações entre os dois grupos de contas.

<p align="center"><a href="assets/briefing-window.webp"><picture><source media="(prefers-reduced-motion: no-preference)" srcset="assets/work-motion.webp"><img src="assets/briefing-window.webp" alt="Quatro abas de arquivos aparecem no topo. A largura das faixas no slide representa os valores. A conversa com o Agent continua visível à direita." width="1200"></picture></a></p>

<p align="center"><sub>Os quatro exemplos em chinês foram preparados manualmente e abertos na área de trabalho do FundsTrace.<br><a href="assets/briefing-window.webp?raw=1">Imagem&nbsp;em&nbsp;tamanho&nbsp;real</a> &ensp; <a href="assets/work-motion.webp?raw=1">Ver&nbsp;a&nbsp;troca&nbsp;entre&nbsp;os&nbsp;quatro&nbsp;arquivos</a></sub></p>

<p align="center"><a href="samples/analysis.docx?raw=1">Relatório&nbsp;Word&nbsp;·&nbsp;8&nbsp;páginas</a> &emsp; <a href="samples/concentration.pptx?raw=1">PowerPoint&nbsp;·&nbsp;10&nbsp;slides</a> &emsp; <a href="samples/transfers.xlsx?raw=1">Excel&nbsp;·&nbsp;8&nbsp;planilhas</a> &emsp; <a href="samples/connections.canvas?raw=1">Quadro&nbsp;Canvas&nbsp;·&nbsp;35&nbsp;nós</a></p>

<details>
<summary>Ver as páginas originais</summary>

**Relatório Word · 8 páginas** · <a href="assets/report-window.webp?raw=1">Ver na área de trabalho</a>

<p align="center"><a href="assets/folio/report.webp?raw=1"><img src="assets/folio/report.webp" alt="Primeira página do relatório. O resumo aponta a participação das três primeiras contas, um pagamento anterior e os comprovantes a verificar." width="580"></a></p>

**PowerPoint · 10 slides** · <a href="assets/briefing-window.webp?raw=1">Ver na área de trabalho</a>

<p align="center"><a href="assets/folio/04.webp?raw=1"><img src="assets/folio/04.webp" alt="A Tingxiu recebeu de cinco contas e pagou a outras cinco. Quanto mais larga a faixa, maior o valor." width="1200"></a></p>

 - [Página 01](assets/folio/01.webp?raw=1) · Concentração dos pagamentos. Três contas receberam 77,16% do total pago pela Tingxiu.
 - [Página 02](assets/folio/02.webp?raw=1) · Comparação diária. O dia 16 de abril lidera em valor e o dia 21, em número de transações.
 - [Página 03](assets/folio/03.webp?raw=1) · Somando entradas e saídas, a Tingxiu fica em primeiro lugar e a Shuangting em segundo.
 - [Página 04](assets/folio/04.webp?raw=1) · A Tingxiu recebeu de cinco contas e pagou a outras cinco. Quanto mais larga a faixa, maior o valor.
 - [Página 05](assets/folio/05.webp?raw=1) · A Shuangting ficou em segundo lugar entre cinco destinatários, com 361.279,92 CNY.
 - [Página 06](assets/folio/06.webp?raw=1) · A Qinlu recebeu dois pagamentos. A linha 432 é anterior ao crédito da Shuangting e a linha 956 é posterior.
 - [Página 07](assets/folio/07.webp?raw=1) · A Zhaodao recebeu o maior pagamento individual. Com dois pagamentos, a Zhetai teve o maior total por conta.
 - [Página 08](assets/folio/08.webp?raw=1) · No oitavo pagamento, o total acumulado chegou a 380.710,07 CNY e ultrapassou pela primeira vez o valor recebido.
 - [Página 09](assets/folio/09.webp?raw=1) · Após o crédito, nove contas receberam 522.597,86 CNY. As três primeiras ficaram com 58,65% do total.
 - [Página 10](assets/folio/10.webp?raw=1) · Dois recortes. Para a Tingxiu, contam todos os pagamentos do período. Para a Shuangting, só os pagamentos após o crédito.

**Excel · 8 planilhas** · <a href="assets/workbook-window.webp?raw=1">Ver na área de trabalho</a>

<p align="center"><a href="assets/folio/summary.webp?raw=1"><img src="assets/folio/summary.webp" alt="Visão geral da pasta de trabalho. As seções mostram as duas contas, o período antes e depois do crédito e os rankings com as linhas de origem." width="1200"></a></p>

**Quadro Canvas · 35 nós** · <a href="assets/board-window.webp?raw=1">Ver na área de trabalho</a>

<p align="center"><a href="assets/folio/board.webp?raw=1"><img src="assets/folio/board.webp" alt="Quadro completo. As setas dos pagamentos entre os dois grupos de contas aparecem separadas dos links para os documentos de apoio." width="1200"></a></p>

</details>

## Siga as referências da Wiki até a fonte

Três links ligam as transações da Tingxiu ao slide 8. No oitavo pagamento após o crédito, o total pago pela Shuangting ultrapassou pela primeira vez o valor recebido.

<p align="center"><a href="assets/references.webp"><picture><source media="(prefers-reduced-motion: no-preference)" srcset="assets/references-motion.webp"><img src="assets/references.webp" alt="Quatro itens em destaque no grafo de conhecimento ligam o resumo das transações à sequência de pagamentos, ao oitavo pagamento e ao gráfico acumulado." width="1200"></picture></a></p>

<p align="center"><sub>Visualização offline, somente para leitura. As notas foram organizadas manualmente. As conexões do grafo de conhecimento representam referências.<br><a href="assets/references.webp?raw=1">Imagem&nbsp;em&nbsp;tamanho&nbsp;real</a> &ensp; <a href="assets/references-motion.webp?raw=1">Ver&nbsp;animação</a> &ensp; <a href="assets/timeline-note.webp?raw=1">Ler&nbsp;a&nbsp;nota</a> &ensp; <a href="assets/reference-page.webp?raw=1">Ver&nbsp;o&nbsp;gráfico&nbsp;no&nbsp;slide&nbsp;8</a></sub></p>

Com o mecanismo da base de conhecimento instalado e os modelos necessários configurados, pesquise nos documentos do caso e siga as citações da Wiki.

Se a referência identificar uma única posição, abra a linha ou célula original. Caso contrário, confira o documento de origem. A biblioteca geral serve apenas de referência. O resumo da Wiki não é uma prova independente do documento que resume. <a href="../../docs/knowledge/background-lookup.md">Verificação de citações</a>

<details>
<summary>Como verificar as citações da Wiki e da base de conhecimento</summary>

<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="assets/figures/pt-BR/wiki-dark.svg"><img src="assets/figures/pt-BR/wiki.svg" width="710" alt="Quando a posição é única, a citação da Wiki leva à linha ou à célula original. Nos demais casos, ela leva ao arquivo de origem."></picture></p>

</details>

## Outras demonstrações

As demonstrações a seguir usam outros extratos fictícios. As contas e os valores são independentes dos que aparecem no filme.

<details>
<summary>Agent · Confira as despesas no extrato</summary>

<p align="center"><a href="assets/conversation.mp4?raw=1"><img src="assets/north.webp" alt="Janela completa do FundsTrace. À esquerda, a seta azul-clara marca a relação selecionada. À direita, o Agente lista data, valor e linha de origem das duas transferências." width="1200"></a></p>

<p align="center"><sub>Aplicativo em chinês · Extrato fictício · Três perguntas e respostas roteirizadas<br><a href="assets/north.webp?raw=1">Ver em tamanho real</a> &nbsp;·&nbsp; <a href="assets/conversation.mp4?raw=1">Ver as três perguntas e respostas · 42 s</a> &nbsp;·&nbsp; <a href="film.pt-BR.md#agent">Ler a descrição das cenas</a></sub></p>

Some os valores das linhas 8 e 11 do extrato. Os pagamentos de 12.430,86 e 1.860,79 yuans correspondem aos 14.291,65 yuans da fatura final.

<p><a href="samples/北仓运费.csv?raw=1">22 transações (CSV)</a> &nbsp;·&nbsp; <a href="samples/review.docx?raw=1">Parecer (Word)</a> &nbsp;·&nbsp; <a href="samples/review.canvas?raw=1">Documentos de apoio (Canvas)</a> &nbsp;·&nbsp; <a href="samples/briefing.pptx?raw=1">Três slides (PPT)</a></p>

Os exemplos estão em chinês. O parecer, o quadro e os slides foram preparados com base no mesmo extrato fictício.

</details>

<details>
<summary>Da citação na Wiki ao original</summary>

<p align="center"><a href="assets/library.mp4?raw=1"><img src="assets/library.webp" alt="A nota de conferência do frete de abril mostra os dois pagamentos, a diferença e os verbetes relacionados à direita." width="1200"></a></p>

<p align="center"><sub>O frete noturno inclui carga e descarga? A referência leva à tabela de preços original. A gravação mostra o leitor offline em modo de leitura, com verbetes organizados manualmente a partir de sete arquivos fictícios.<br><a href="assets/library.mp4?raw=1">Conferir a fonte · 35 s</a> &nbsp;·&nbsp; <a href="assets/library.webp?raw=1">Ver em tamanho real</a> &nbsp;·&nbsp; <a href="assets/library-links.webp?raw=1">Abrir o grafo de conhecimento</a> &nbsp;·&nbsp; <a href="assets/library-source.webp?raw=1">Abrir a tabela de preços</a></sub></p>

<details>
<summary>Da saída de 22 de abril à fatura final</summary>

O caminhão saiu à noite. O recibo foi assinado no dia seguinte. Qual data define a tarifa?

<p align="center"><a href="assets/note-link.webp?raw=1"><img src="assets/note-link.webp" alt="O editor sugere o tópico existente sobre recibos assinados após a meia-noite." width="1200"></a></p>

<p align="center"><sub>Digite <code>[[跨日</code> na nota de conferência e escolha o tópico sobre recibos assinados após a meia-noite.<br><a href="assets/note-saved.webp?raw=1">Ler a nota salva</a></sub></p>

Neste contrato vale o horário de saída. No grafo de conhecimento, a opção “查关联” liga a viagem extra à fatura final em três passos.

<p align="center"><a href="assets/citations.mp4?raw=1"><img src="assets/note-path.webp" alt="Três referências ligam o registro de saída, o resumo das duas viagens extras, a nota de conferência e o resumo da fatura final." width="1200"></a></p>

<p align="center"><sub>As setas apontam para os itens citados. Capturas da janela inteira em sequência. O programa de teste salva a nota fictícia em um arquivo separado e reabre o arquivo para conferir os links.<br><a href="assets/citations.mp4?raw=1">Ver a nota e os três links · 24 s</a> &nbsp;·&nbsp; <a href="assets/note-path.webp?raw=1">Ver em tamanho real</a> &nbsp;·&nbsp; <a href="film.pt-BR.md#notes">Ler a descrição das cenas</a></sub></p>

</details>

</details>

<details>
<summary>Quais transferências formam essa ligação?</summary>

<p align="center"><a href="assets/follow.mp4?raw=1"><img src="assets/trace.webp" alt="O menu circular na seta entre a empresa de alimentos e a transportadora destaca a opção de rastrear saídas." width="1200"></a></p>

<p align="center"><sub>Clique com o botão direito na conta para ver as transações ou na seta para conferir as saídas seguintes. O destino dos 12.430,86 CNY ainda é incerto. O ponto amarelo abre os registros a conferir.<br><a href="assets/follow.mp4?raw=1">Rastrear pelo menu de contexto · 42 s</a> &nbsp;·&nbsp; <a href="assets/trace.webp?raw=1">Ver em tamanho real</a> &nbsp;·&nbsp; <a href="assets/inquiry.webp?raw=1">Menu da conta</a> &nbsp;·&nbsp; <a href="assets/outbound.webp?raw=1">Registros a conferir</a></sub></p>

<details>
<summary>Ver a linha de origem</summary>

<p align="center"><a href="assets/direction.webp?raw=1"><img src="assets/direction.webp" alt="A janela inteira mostra a ligação selecionada e as duas transferências correspondentes no painel direito." width="1200"></a></p>

<p align="center"><sub>Veja as transferências no mesmo sentido ao lado do grafo.</sub></p>

<p align="center"><a href="assets/original.webp?raw=1"><img src="assets/original.webp" alt="O registro original mostra o arquivo, a planilha, o número da linha e a indicação de entrada ou saída." width="1200"></a></p>

<p align="center"><sub>A linha 8 de 北仓运费.csv registra 12.430,86 CNY pelas viagens regulares de abril, referência DZ-2604-17.</sub></p>

</details>

</details>

<details>
<summary>Quem pagou a esta conta e quem recebeu dela?</summary>

Clique duas vezes em uma conta para ver apenas as conexões diretas. Escolha a disposição em camadas no sentido dos pagamentos e arraste os grupos para separar os valores dos números das contas.

<p align="center"><a href="assets/coast.mp4?raw=1"><img src="assets/coast.webp" alt="Oito contas. Quatro setas chegam a 岸桥配送 e três saem dela. A seta azul-turquesa aponta para 翰园物流." width="1200"></a></p>

<p align="center"><sub>Uma conta entre 128 contas fictícias. À esquerda ficam os quatro pagadores e à direita, os três destinatários.<br><a href="assets/coast.mp4?raw=1">Ver a organização do grafo · 27 s</a> &nbsp;·&nbsp; <a href="assets/coast.webp?raw=1">Ver em tamanho real</a> &nbsp;·&nbsp; <a href="assets/shore.webp?raw=1">Ver as 128 contas</a></sub></p>

</details>

<details>
<summary>Para quem os dois destinatários pagaram?</summary>

A conta FT-3917 pagou às contas FT-8046 e FT-9381. As duas fizeram pagamentos à FT-8603 depois. A linha 16 registra 3.340,96 CNY e a linha 18, 4.240,27 CNY.

<p align="center"><a href="assets/meeting.mp4?raw=1"><img src="assets/warehouse-centre.webp" alt="FT-8603 no centro do grafo. À esquerda, duas entradas de 3.340,96 e 4.240,27 CNY. À direita, outra seta indica saídas." width="1200"></a></p>

<p align="center"><sub>Cinco cliques duplos no grafo de frete. Siga duas setas no sentido do pagamento e volte à FT-3917 pelas outras duas, no sentido contrário.<br><a href="assets/meeting.mp4?raw=1">Ver os cinco cliques duplos · 26 s</a> &nbsp;·&nbsp; <a href="assets/warehouse-centre.webp?raw=1">Ver em tamanho real</a></sub></p>

<details>
<summary>Conferir as quatro setas no extrato</summary>

<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="assets/figures/pt-BR/fork-dark.svg"><img src="assets/figures/pt-BR/fork.svg" width="596" alt="Diagrama em CNY. A conta FT-3917 pagou 14.291,65 à FT-8046 e 5.100,10 à FT-9381. Essas duas contas pagaram 3.340,96 e 4.240,27, respectivamente, à FT-8603."></picture></p>

<p align="center"><sub>Quatro relações de pagamento no extrato de frete, em CNY. O círculo dourado marca o destinatário em comum.</sub></p>

Ver as outras três contas &nbsp; <a href="assets/warehouse-origin.webp?raw=1">FT-3917</a> &nbsp;·&nbsp; <a href="assets/warehouse-in.webp?raw=1">FT-8046</a> &nbsp;·&nbsp; <a href="assets/warehouse-out.webp?raw=1">FT-9381</a>

</details>

A continuidade de um caminho, por si só, não comprova que o mesmo dinheiro passou por todas as contas nem determina a natureza dos pagamentos.

Reproduza as transferências em ordem cronológica. A busca por ciclos identifica caminhos que voltam à conta de partida.

<p align="center"><a href="assets/chronology.webp?raw=1"><picture><source media="(prefers-reduced-motion: no-preference)" srcset="assets/chronology.webp"><img src="assets/dates.webp" alt="Janela inteira durante a reprodução. O grafo recebe novas transferências conforme chega a hora de cada uma." width="1200"></picture></a></p>

<p align="center"><sub>Reproduza as transferências em sequência para ver quando cada conexão surgiu.<br><a href="assets/dates.webp?raw=1">Imagem em tamanho real</a> &nbsp;·&nbsp; <a href="assets/chronology.webp?raw=1">Ver em ordem cronológica · 4,4 s</a></sub></p>

A pesquisa de caminhos e ciclos tem limites de escopo, número de saltos e quantidade de resultados.

</details>

<details>
<summary>O que entra em cada exportação?</summary>

- Os grafos em PNG, PDF e HTML interativo mostram o que está visível no momento.
- O Excel inclui todas as transações rastreadas neste espaço de análise, até as que correspondem a ligações ocultas.
- O relatório HTML do caso inteiro refaz a análise com os parâmetros da última execução bem-sucedida.

<p align="center"><a href="assets/scope.mp4?raw=1"><img src="assets/scope.webp" alt="A opção PNG mostra a seleção filtrada com 11 de 16 contas e 11 de 17 relações." width="1200"></a></p>

<p align="center"><sub>O grafo mostra 15 transações até 9 de maio. Ao selecionar Excel, a exportação inclui as 22 transações rastreadas nesta tela.<br><a href="assets/scope.mp4?raw=1">Comparar o conteúdo das exportações · 25 s</a> &nbsp;·&nbsp; <a href="assets/scope.webp?raw=1">Ver em tamanho real</a> &nbsp;·&nbsp; <a href="assets/interval.webp?raw=1">Período selecionado</a> &nbsp;·&nbsp; <a href="assets/workbook.webp?raw=1">Conteúdo do Excel</a></sub></p>

Antes de compartilhar uma exportação, confira os campos sensíveis e as transações ligadas às conexões ocultas. <a href="../../docs/workspace-guide.md">Guia do espaço de análise</a>

</details>

Cada espaço de análise mantém os próprios grupos de contas, notas e disposição. <a href="../../docs/workspace-guide.md">Guia do espaço de análise</a>

As imagens mostram a interface em chinês com dados fictícios, a partir do código-fonte do FundsTrace 0.2.1. Confira a versão do instalador na seção Releases do GitHub. <a href="film.pt-BR.md">Todos os vídeos e descrições</a>

## Usar no Windows

<p><a href="https://fundstrace.cn/download.html">Guia de download para Windows</a> &nbsp;·&nbsp; <a href="https://github.com/Eysn0130/FundsTrace/releases/latest">Última versão publicada</a> &nbsp;·&nbsp; <a href="https://fundstrace.cn/download.html#hardware">Requisitos do sistema</a> &nbsp;·&nbsp; <a href="../../docs/desktop-delivery.md">Instalação e atualização</a></p>

Confira no site oficial os requisitos para Windows x64 e escolha o instalador na seção Releases do GitHub. Se o instalador não tiver assinatura, verifique a origem e a soma de verificação antes de executá-lo.

Antes de atualizar, feche o aplicativo e faça uma cópia da pasta de dados e dos arquivos de origem. A versão 0.2.1 usa uma pasta separada, <code>data-v2</code>. Os casos da pasta <code>data</code> não migram automaticamente.

Os casos ficam no computador. O pacote <code>.fundcase</code> não inclui os originais enviados. Faça um backup separado desses arquivos. A importação e o rastreamento dispensam modelos. Para inferência local, baixe os modelos à parte ou importe-os sem conexão. <a href="https://fundstrace.cn/docs.html#data">Dados e backup</a>

## Uma transferência em dois extratos

Reúna extratos de bancos e instituições de pagamento em Excel, CSV ou PDF compatível. Confira, coluna por coluna, data e hora, conta, valor e sentido da operação.

Quando o débito e o crédito são confirmados como a mesma transferência, o FundsTrace conta a operação uma vez e mantém os dois registros originais. Registros sem confirmação contam separadamente. Os valores são totalizados por moeda.

<p><a href="../../docs/import-lifecycle.md">Importação e recuperação</a> &nbsp;·&nbsp; <a href="../../docs/money-contract.md">Valores e moedas</a></p>

O site traz outro extrato para praticar, com 12 transações fictícias. Abra uma seta que reúna várias transferências e confira cada uma na linha de origem.

<p><a href="https://fundstrace.cn/docs.html#examples">Seguir o passo a passo</a> &nbsp;·&nbsp; <a href="https://fundstrace.cn/assets/fundstrace-synthetic.csv">Baixar o extrato fictício em CSV</a></p>

<details>
<summary>Como conferir o resultado do exercício?</summary>

Importe só um dos dois arquivos. O grafo completo tem 7 contas e 8 relações direcionadas. Na seta de SYN-C001 para SYN-F001, as linhas 6 e 10 somam 162.500,50 CNY. Ao todo, SYN-F001 recebeu quatro pagamentos que somam 437.501,00 CNY.

<p><a href="../../docs/examples/harbor-path/fundstrace-synthetic.xlsx?raw=1">Mesmo extrato em XLSX</a> &nbsp;·&nbsp; <a href="../../docs/examples/harbor-path/README.md">Passo a passo e exemplos de exportação</a></p>

</details>

## Quando o processo 2+1 pede uma revisão?

As regras analisam primeiro a função das colunas, se dois registros representam a mesma transferência e o destino dos valores.

Com o 2+1 ativado, dois modelos locais avaliam de forma independente as pendências elegíveis que têm documentação original. Se discordarem ou a confiança for baixa, o DeepSeek Harness pode coordenar uma revisão.

<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="assets/figures/pt-BR/review-dark.svg"><img src="assets/figures/pt-BR/review.svg" width="680" alt="Dois modelos fazem análises independentes. Há uma revisão adicional quando necessário. A fonte precisa ser verificada antes de aceitar o resultado."></picture></p>

Para aceitar o resultado, o programa precisa reler e verificar a fonte. O que continuar em aberto exige conferência humana.

O 2+1 depende da compilação para Windows, dos modelos locais e das configurações. Na configuração do código-fonte 0.2.1 para Windows, a revisão isolada vem desativada. <a href="../../docs/decision-acceptance.md">Condições de revisão</a>

## Como o FundsTrace funciona no seu computador

<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="assets/figures/pt-BR/layers-dark.svg"><img src="assets/figures/pt-BR/layers.svg" width="760" alt="O Electron gerencia a janela e o serviço local. A interface acessa o serviço Python pela FastAPI. O DuckDB guarda os dados do caso separados dos originais."></picture></p>

<p align="center"><sub>Arquitetura da aplicação e dos dados locais</sub></p>

- O <a href="https://www.electronjs.org/">Electron</a> gerencia as janelas e o serviço Python local. O <a href="https://g6.antv.antgroup.com/">G6</a> desenha as relações entre as contas e o <a href="https://react.dev/">React</a> compõe os painéis de casos e importação.
- A <a href="https://fastapi.tiangolo.com/">FastAPI</a> expõe a API dos casos. O <a href="https://duckdb.org/">DuckDB</a> armazena os dados. Módulos em <a href="https://rust-lang.org/">Rust</a> processam parte das células XLSX e codificam e decodificam dados temporários da importação.
- O <a href="https://github.com/ggml-org/llama.cpp">llama.cpp</a> executa a inferência local. A base de conhecimento usa o <a href="https://github.com/Tencent/WeKnora">WeKnora</a> Lite.
- O Agent usa o <a href="https://github.com/deepseek-ai/deepseek-harness">DeepSeek Harness</a> (DSH). O plugin do espaço de análise oferece procedimentos de conferência por meio de Skills e consultas de somente leitura aos casos via MCP.

<p><a href="../../docs/evolution.md">Arquitetura e evolução</a> &nbsp;·&nbsp; <a href="../../docs/api-contract.md">Contrato da API</a> &nbsp;·&nbsp; <a href="../../THIRD_PARTY_NOTICES.md">Avisos de terceiros</a></p>

<details>
<summary>Código e documentação</summary>

<p><a href="../../design-qa.md">Verificação do design</a> &nbsp;·&nbsp; <a href="../../docs/performance.md">Métodos de medição de desempenho</a> &nbsp;·&nbsp; <a href="../../docs/brand/README.md">Material de marca</a> &nbsp;·&nbsp; <a href="../../docs/source-boundaries.md">Limites do código e dos dados</a> &nbsp;·&nbsp; <a href="../../CONTRIBUTING.md">Guia de contribuição</a></p>

**Testar com dados fictícios a partir do código**

Em um terminal POSIX, use Python 3.11, Node 22.22.1 e uv na raiz do repositório. Abra o endereço local indicado no terminal. Pressione Ctrl+C para sair e remover os dados temporários.

~~~sh
uv venv --python 3.11
uv pip sync requirements-dev.lock
npm --prefix frontend ci
npm --prefix frontend run build
.venv/bin/python scripts/preview_synthetic.py
~~~

</details>

## Como contribuir

Uma coluna foi interpretada de forma incorreta? Alguma parte do guia ficou confusa? Conte para a gente.

- <a href="https://github.com/Eysn0130/FundsTrace/issues">Relatar um problema</a> · Informe o sistema operacional, a versão do aplicativo, os passos para reproduzir o problema, o resultado esperado e o que aconteceu. Anexe apenas o mínimo de dados fictícios necessário. Não envie transações reais, arquivos originais, credenciais nem pastas locais de dados.
- <a href="../../CONTRIBUTING.md">Guia de contribuição</a> · Antes de alterar o código, leia o guia de contribuição e as regras sobre fontes e dados. Trate um problema por vez e inclua os testes relevantes e seus resultados. É preciso confirmar separadamente os direitos concedidos para contribuições externas. <a href="../../docs/source-boundaries.md">Limites do código e dos dados</a>

Agradecemos a quem reproduz erros, confere formatos de extrato e melhora o código e a documentação.

<a href="https://github.com/Eysn0130/FundsTrace/graphs/contributors">Colaboradores no GitHub</a> &nbsp; <a href="#star-history"><picture><source media="(prefers-color-scheme: dark)" srcset="assets/star-link-dark.svg"><img src="assets/star-link.svg" width="173" alt="Ver histórico de estrelas"></picture></a>

## Licença

O código-fonte do FundsTrace está disponível sob a licença “循迹 FundsTrace 社区使用与源码许可协议 1.0”. Prevalece o texto em chinês. Estudo pessoal, pesquisa e análise pessoal sem fins comerciais são gratuitos. Pelas regras gerais, testes ou uso por instituições, uso comercial e serviços online para terceiros exigem autorização prévia por escrito.

Para distribuir uma versão modificada, mantenha os avisos e publique todo o código-fonte correspondente. As licenças MIT anteriores, os direitos de terceiros e as autorizações especiais continuam em vigor.

<p><a href="../../LICENSE">Texto em chinês e tradução de referência em inglês</a> &nbsp;·&nbsp; <a href="../../docs/licensing.en.md">Termos e contato para licenciamento</a> &nbsp;·&nbsp; <a href="../../THIRD_PARTY_NOTICES.md">Avisos de terceiros</a> &nbsp;·&nbsp; <a href="share.md#pt-br">Compartilhar o FundsTrace</a></p>

## Star History

<p align="center"><a href="https://www.star-history.com/#Eysn0130/FundsTrace&amp;Date"><picture><source media="(prefers-color-scheme: dark)" srcset="assets/stars-dark.svg"><img src="assets/stars.svg" width="580" alt="Estrelas no GitHub em 2026. Três em 1º de novembro, seis em 1º de dezembro e sete em 29 de dezembro."></picture></a></p>

<p align="center"><sub>Contagens públicas em três datas. A linha une apenas as observações. <a href="https://www.star-history.com/#Eysn0130/FundsTrace&amp;Date">Ver no Star History</a></sub></p>
