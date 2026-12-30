# 让字幕在意思完整的地方换行

八种语言现各有九轨在用，分别是《资金的去向》、54 秒问答和七段独立练习。两部新片的短句与长说明见[逐项比较](edition.tsv)，实际播放器验收见[宽度记录](wide.md)。此前的 42 秒品牌片和八条字幕作为历史样件单独保留。

下文记录[上一版文字稿](https://github.com/Eysn0130/FundsTrace/blob/6aa4e478711a436bd73a3e023e6f32e6bfec8b98/.github/showcase-021/film.md)与 [WebVTT 字幕](../site/tracks)的第二次校读。先按操作、结果和数字对照，随后在窄屏暂停，读每行的开头和结尾。三处典型问题是把账户往来写成商业洽谈，把另五个账户误读成总共五户，以及把「右键点击」拆在两行。

## 断行举例

下表用「／」表示换行。按原有时间定位，只改排字的地方保留原话。涉及事实或动作的改写在下一节另列。底图、语种、回答、金额和时间码均未因这次校读发生变化。

| 字幕 | 采用的断行 | 原因 |
| --- | --- | --- |
| 简中 · 共同收款 | 北仓的合成图上有 16 个账户。／双击岚汀食品。 | 先数清全图，再做一次双击。 |
| 繁中 · 画布 | 放大「岸桥配送」後按兩下，／只看直接往來。 | 「按兩下」是一个动作。屏幕内的户名保留原字。 |
| 日文 · 追踪 | 入金先の口座を／右クリックして明細を開きます。 | 不在「右クリック」内换行。 |
| 英文 · 共同收款 | FT-3917 paid FT-8046 and FT-9381.／Who did both pay? | 两个账号并排，下一行单独提问。 |
| 韩文 · 笔记 | 4월 22일 배차 기록과／최종 정산서를 선택합니다. | 两份材料分行，保留完整标题。 |

## 文字选择

39 条字幕轨共有 89 处调整。其中 76 处只调整行分界，13 处修改措辞。另有 8 处图说或逐镜说明改写。与[原稿取舍](lines.tsv)分开计数。表内名称为影片文件名，省略扩展名，时间取画面说明显示的整秒。

| 语种和镜头 | 采用 | 另案一 | 另案二 | 取舍理由 |
| --- | --- | --- | --- | --- |
| ja · conversation 00:00 | 左にグラフ、右に会話。台本に沿って3往復を再生します。 | 左は取引図、右は台本による会話です。 | 左にグラフ、右に3往復の対話例。 | 左右各一物，再明示三轮均按脚本播放。 |
| ja · conversation 00:14 | 初稿は14,611.65人民元。実際の支払額を320人民元上回ります。 | 初稿と実際の支払額には320人民元の差があります。 | 初稿の金額は14,611.65人民元です。 | 让初稿与差额分别占一行，保留两数及方向。 |
| en · library 00:16 | The clause on night rates and handling appears on the right. | The payment terms are on the right. | The night rate and handling clause appears on the right. | 让条款作单一主语，夜间运价和装卸并列。 |
| en · coast 00:05 | Zoom in. Double-click one account to see its direct connections. | Zoom in. Double-click to see direct trading partners. | Double-click an account to show its neighbours. | 画布只证明账户间有直接往来，保留实际双击动作。 |
| en · meeting 00:23 | A shared payee doesn’t prove the same funds moved on. | The two payments share a recipient. | A shared payee cannot prove onward transfer. | 明确待证的是两笔支出是否来自先前入账。 |
| fr · conversation 00:19 | Deux frais de manutention en trop ? Vérifiez les justificatifs. | L’écart correspond à deux frais de manutention. | Deux suppléments. Vérifiez les heures de départ. | 用问句保留当前仍需核实的口径，完整显示装卸费。 |
| fr · conversation 00:31 | La manutention est incluse la nuit. La facture finale déduit 320 CNY. | La manutention est comprise dans le tarif. | Le tarif couvre les frais. Déduction de 320 CNY. | 让夜间条件和 320 元的处理各占一行。 |
| ru · conversation 00:19 | Разница равна двум сборам за погрузку и разгрузку. | Две доплаты дают эту разницу. | Разница равна двум сборам за погрузку. Проверьте время и итоговый счёт. | 统一装卸范围，后续时间核查由紧随的画面交代。 |
| ru · library 00:16 | Справа — условия ночного тарифа, включая погрузку и разгрузку. | Справа виден пункт о ночном тарифе и погрузке. | Условия для ночных рейсов показаны справа. | 标出阅读位置，并写全装与卸两项。 |
| ru · follow 00:27 | Путь неясен. Нажмите на жёлтую точку и проверьте два пункта. | Путь не установлен. Жёлтая точка открывает два пункта для сверки. | Два пункта для проверки. | 320 像素下长行过满，保留未定、黄点和两项，改用动词。 |
| pt-BR · conversation 00:19 | Duas taxas de carga e descarga explicam a diferença? Confira os registros. | A diferença bate com duas taxas de carga e descarga. Confira os documentos. | A diferença equivale a duas cobranças. | 保留追问与核对动作，把完整收费名称放在同一行。 |
| pt-BR · conversation 00:31 | À noite, a tarifa inclui carga e descarga. Foram deduzidos 320 CNY. | A tarifa noturna cobre a carga. | O valor noturno já inclui carga e descarga. Desconto de 320 CNY. | 先写夜间运价含装卸，再写调减金额。 |
| pt-BR · library 00:16 | À direita, veja a tarifa noturna e as condições de carga e descarga. | À direita, o trecho sobre tarifa noturna e manuseio. | À direita, a cláusula da tarifa noturna. | 按装卸条款统一术语，保留出现位置。 |
| pt-BR · fundstrace 00:30 说明 | De volta ao grafo do frete, clique duas vezes em FT-3917. Das 16 contas, restam seis. São a conta selecionada e as cinco com transferências diretas para ela ou a partir dela. | Ao voltar ao grafo, vemos seis contas. | O clique duplo revela os vizinhos de FT-3917. | 保留付款和收款两向，交代选择后共六户。 |
| pt-BR · meeting 00:03 说明 | Ficam seis contas ao todo. Cinco delas têm transferências diretas com FT-3917. | As contas têm ligação direta. | Ficam a conta e as cinco que negociaram diretamente com ela. | 只说账上有转账，不推断双方生意。 |
| ko · fundstrace 00:30 说明 | 운송비 그래프로 돌아가 FT-3917을 더블 클릭합니다. 16개 중 FT-3917과 그 입출금 상대 계좌 5개, 모두 6개만 남습니다. | FT-3917을 선택하면 계좌 6개가 남습니다. | FT-3917과 그 거래 상대를 살펴봅니다. | 指出所选账户及其余五户，限定收付关系。 |
| ko · meeting 00:03 说明 | 화면에는 FT-3917과 거래 상대 계좌 5개를 합쳐 총 6개가 남습니다. | 상대 계좌 5개가 보입니다. | 선택한 계좌와 직접 거래한 계좌 다섯 개가 남습니다. | 让五个对手方与总数六户同句。 |
| ja · meeting 00:03 说明 | FT-3917 と、その送金元・送金先にあたる 5 口座の計 6 口座が残ります。 | 5 口座が表示されます。 | FT-3917 と直接取引のある 5 口座が残ります。 | 明确中心账户仍在画布上，避免误读为总共五户。 |
| pt-BR · library 00:16 说明 | Selecione a cláusula sobre a tarifa noturna e os serviços de carga e descarga. O trecho original aparece à direita. | O trecho sobre a tarifa aparece à direita. | Confira os custos de carga e descarga à direita. | 保留动作与原文位置，和账单使用同一运价术语。 |
| ru · library 00:16 说明 | Выберите пункт о ночном тарифе, погрузке и разгрузке. Справа появится отрывок из документа. | Откройте пункт о тарифах. | Справа виден пункт о погрузке. | 把两个收费动作写全，按点击顺序交代原文位置。 |
| ru · library 图说 | Входят ли погрузка и разгрузка в ночной тариф? | Входит ли погрузка в ночной тариф? | Как рассчитывается ночной тариф? | 标题和引文都写明装卸，读者可以带着同一个问题查看原页。 |
