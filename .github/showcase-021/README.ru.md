<p align="center"><a href="../README.md">🇨🇳&#160;简&#8288;体&#8288;中&#8288;文</a> &thinsp;<a href="README.en.md">🇺🇸&#160;English</a> &thinsp;<a href="README.ja.md">🇯🇵&#160;日&#8288;本&#8288;語</a> &thinsp;<a href="README.fr.md">🇫🇷&#160;Français</a> &thinsp;<strong>🇷🇺&#160;Русский</strong> &thinsp;<a href="README.pt-BR.md">🇧🇷&#160;Português</a> &thinsp;<a href="README.ko.md">🇰🇷&#160;한&#8288;국&#8288;어</a> &thinsp;<a href="README.zh-TW.md">🇹🇼&#160;繁&#8288;體&#8288;中&#8288;文</a></p>

<h1 align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="assets/title-dark.webp"><img src="assets/title.webp" width="1200" alt="循迹 FundsTrace"></picture></h1>

<p align="center"><strong>Анализ операций и отслеживание движения средств</strong><br>Соберите выписки в один граф на своём компьютере. Задайте вопрос в панели Agent и по связям найдите исходные записи.</p>

<p align="center"><a href="https://fundstrace.cn/"><strong>Сайт</strong></a> · <a href="https://fundstrace.cn/download.html"><strong>Windows</strong></a> · <a href="https://fundstrace.cn/docs.html"><strong>Гид</strong></a> · <a href="assets/panorama.mp4?raw=1"><strong>Фильм</strong></a></p>

<p align="center"><a href="assets/payments.webp"><picture><source media="(prefers-reduced-motion: no-preference)" srcset="assets/payments-motion.webp"><img src="assets/payments.webp" alt="Окно FundsTrace целиком. Слева пять стрелок ведут к «Тинсю» и ещё пять идут от неё. Справа Agent показывает сумму и долю каждого получателя." width="1200"></picture></a></p>

<p align="center"><sub>Интерфейс на китайском · Вымышленные операции · Диалог с Agent по сценарию<br><a href="assets/payments.webp?raw=1">Окно&nbsp;целиком</a> &ensp; <a href="assets/payments-motion.webp?raw=1">Смотреть&nbsp;анимацию</a> &ensp; <a href="assets/analysis.mp4?raw=1">Три&nbsp;вопроса&nbsp;Agent&nbsp;·&nbsp;54&nbsp;с</a> &ensp; <a href="film.ru.md#analysis">Описание&nbsp;сцен</a></sub></p>

## Куда уходят деньги

Выберите один перевод среди 1 024 счетов. Перейдите к счёту получателя, чтобы увидеть, что происходило до и после зачисления.

<p align="center"><a href="assets/panorama.mp4?raw=1"><img src="assets/opening.webp" alt="Первый кадр фильма. Золотая полоса выделяет перевод на 361 279,92 юаня среди вымышленных операций." width="1200"></a></p>

<p align="center"><sub><a href="assets/panorama.mp4?raw=1">Смотреть&nbsp;ролик&nbsp;·&nbsp;33&nbsp;с</a> &ensp; <a href="film.ru.md#film">Описание&nbsp;сцен</a> &ensp; <a href="site/tracks/ru/panorama.vtt?raw=1">WebVTT</a><br>Ролик без звука сочетает 3D-анимацию и запись китайского интерфейса. Операции вымышлены, диалог с Agent идёт по сценарию. Четыре файла подготовлены заранее.</sub></p>

## Задайте вопрос в панели Agent рядом с графом

**Кому перечислили больше всего денег?** «Тинсю» перечислила деньги на пять счетов. На первые три поступило 1 099 814,29 юаня, или 77,16 % всей суммы выплат.

18 апреля «Шуантин» получила от «Тинсю» 361 279,92 юаня. Затем «Шуантин» перечислила на девять счетов 522 597,86 юаня за 11 платежей.

<p align="center"><a href="assets/recipients.webp"><picture><source media="(prefers-reduced-motion: no-preference)" srcset="assets/recipients-motion.webp"><img src="assets/recipients.webp" alt="В центре графа «Шуантин». Слева к ней ведёт одна стрелка, от неё расходятся стрелки к девяти счетам. Справа видны три крупнейшие суммы и номера строк." width="1200"></picture></a></p>

<p align="center"><sub>На первые три счёта поступило 306 487,27 юаня, или 58,65 % суммы последующих выплат. Связи выбраны вручную.<br><a href="assets/recipients.webp?raw=1">Кадр&nbsp;в&nbsp;полном&nbsp;размере</a> &ensp; <a href="assets/recipients-motion.webp?raw=1">Смотреть&nbsp;анимацию</a> &ensp; <a href="assets/analysis.mp4?raw=1">Три&nbsp;вопроса&nbsp;Agent&nbsp;·&nbsp;54&nbsp;с</a></sub></p>

**Крупнейший платёж или наибольшая сумма?** Крупнейший разовый платёж получила «Чжаодао», 99 056,67 юаня. Если сложить суммы по счетам, на первом месте окажется «Чжэтай». Два перевода в её пользу составили 110 858,56 юаня.

Стрелка идёт от счёта плательщика к счёту получателя. Выберите линию и нажмите Enter. Рядом с графом появятся количество переводов, общая сумма и список операций. В разделе «追踪核对» откройте «明细», чтобы сверить имя файла, номер строки и исходные значения полей.

<p align="center"><a href="samples/S-1024.csv?raw=1">Все&nbsp;1 202&nbsp;операции</a> &emsp; <a href="samples/selected.csv?raw=1">Два&nbsp;счёта&nbsp;·&nbsp;23&nbsp;операции</a> &emsp; <a href="samples/chronology.md">Хронология&nbsp;платежей</a></p>

<details>
<summary>Сверить с исходной выпиской</summary>

Суммы в обоих файлах указаны в юанях. В первом столбце выборки сохранены номера исходных строк. Перевод между двумя счетами указан один раз.

Найдите TW-0418-65446 в S-1024.csv. Если считать заголовок первой строкой, перевод находится в строке 443. Платёж из строки 432 прошёл накануне, поэтому в расчёт не входит.

В строке 443 стоит отметка 支出, то есть списание со счёта «Тинсю» (亭岫联运). Для «Шуантин» (霜亭仓储) этот же перевод был поступлением.

Сложите 57 870,23 юаня из строки 469 и 52 988,33 юаня из строки 697, чтобы проверить итоговую сумму поступлений «Чжэтай» (柘台包装).

<p align="center"><a href="assets/folio/07.webp?raw=1"><img src="assets/folio/07.webp" alt="Крупнейший отдельный платёж получила «Чжаодао». По общей сумме лидирует «Чжэтай» с двумя платежами." width="1200"></a></p>

<p align="center"><sub><a href="assets/folio/07.webp?raw=1">Сравнить два расчёта</a></sub></p>

</details>

Даты помогают отобрать платежи для проверки. Чтобы установить, использовались ли для них поступившие средства, нужны другие документы.

<details>
<summary>Найти один и тот же перевод среди 1 024 счетов</summary>

<p align="center"><a href="assets/field.webp?raw=1"><img src="assets/field.webp" alt="На холсте FundsTrace 1 024 счёта вымышленной логистической сети расположены концентрическими кругами." width="1200"></a></p>

<p align="center"><sub>1 202 операции · 1 024 счёта · 1 065 пар с учётом направления</sub></p>

<p align="center"><a href="assets/junction.webp?raw=1"><img src="assets/junction.webp" alt="В центре находится 亭岫联运, слева пять плательщиков, справа пять получателей." width="1200"></a></p>

<p align="center"><sub>Стрелка справа вверху показывает перевод 361 279,92 юаня от 亭岫联运 в адрес 霜亭仓储. Если поместить в центр 霜亭仓储, этот же перевод будет входящим слева.<br><a href="assets/relay.webp?raw=1">Посмотреть перевод со стороны получателя</a></sub></p>

</details>

Не закрывая граф, попросите помощника найти операции за день, сверить сумму или показать, где искать исходную запись.

Модель выбирает запрос, а суммы рассчитывает программа. Инструменты запросов на холсте доступны только локальной модели с разрешением на чтение всего дела. В выборку могут войти операции за пределами графа.

> По умолчанию у помощника полный доступ, в том числе к локальным файлам и сети. Внешние модели, плагины и службы MCP могут передавать данные за пределы компьютера. До включения проверьте разрешения, получателя и состав данных.

<p><a href="../../docs/case-database-tools.md">Доступ к данным дела</a> &nbsp;·&nbsp; <a href="../../desktop/harness/policy/README.md">Разрешения помощника</a></p>

## От графа платежей к отчёту

В отчёте изложены основания для выводов. Слайды сравнивают получателей, в книге Excel приведены расчёты по операциям, а на доске видны связи двух групп счетов.

<p align="center"><a href="assets/briefing-window.webp"><picture><source media="(prefers-reduced-motion: no-preference)" srcset="assets/work-motion.webp"><img src="assets/briefing-window.webp" alt="Вверху четыре вкладки с файлами. Ширина полос на слайде передаёт суммы. Справа виден диалог с Agent." width="1200"></picture></a></p>

<p align="center"><sub>Четыре документа на китайском языке подготовили вручную и открыли в рабочем пространстве FundsTrace.<br><a href="assets/briefing-window.webp?raw=1">Кадр&nbsp;в&nbsp;полном&nbsp;размере</a> &ensp; <a href="assets/work-motion.webp?raw=1">Переключение&nbsp;четырёх&nbsp;файлов</a></sub></p>

<p align="center"><a href="samples/analysis.docx?raw=1">Отчёт&nbsp;Word&nbsp;·&nbsp;8&nbsp;страниц</a> &emsp; <a href="samples/concentration.pptx?raw=1">PowerPoint&nbsp;·&nbsp;10&nbsp;слайдов</a> &emsp; <a href="samples/transfers.xlsx?raw=1">Книга&nbsp;Excel&nbsp;·&nbsp;8&nbsp;листов</a> &emsp; <a href="samples/connections.canvas?raw=1">Доска&nbsp;Canvas&nbsp;·&nbsp;35&nbsp;узлов</a></p>

<details>
<summary>Посмотреть страницы документов</summary>

**Отчёт Word · 8 страниц** · <a href="assets/report-window.webp?raw=1">В рабочем пространстве</a>

<p align="center"><a href="assets/folio/report.webp?raw=1"><img src="assets/folio/report.webp" alt="Первая страница отчёта. В сводке приведены доля первых трёх получателей, более ранняя выплата и список документов для проверки." width="580"></a></p>

**PowerPoint · 10 слайдов** · <a href="assets/briefing-window.webp?raw=1">В рабочем пространстве</a>

<p align="center"><a href="assets/folio/04.webp?raw=1"><img src="assets/folio/04.webp" alt="«Тинсю» получила деньги с пяти счетов и перечислила средства на пять других. Чем шире полоса, тем больше сумма." width="1200"></a></p>

 - [Страница 01](assets/folio/01.webp?raw=1) · Концентрация выплат. На три счёта пришлось 77,16 % суммы всех выплат «Тинсю».
 - [Страница 02](assets/folio/02.webp?raw=1) · Дневные итоги. 16 апреля лидирует по сумме, 21 апреля по числу операций.
 - [Страница 03](assets/folio/03.webp?raw=1) · По сумме поступлений и списаний «Тинсю» на первом месте, «Шуантин» на втором.
 - [Страница 04](assets/folio/04.webp?raw=1) · «Тинсю» получила деньги с пяти счетов и перечислила средства на пять других. Чем шире полоса, тем больше сумма.
 - [Страница 05](assets/folio/05.webp?raw=1) · Среди пяти получателей «Шуантин» занимает второе место с суммой 361 279,92 юаня.
 - [Страница 06](assets/folio/06.webp?raw=1) · «Циньлу» получила два платежа. Платёж из строки 432 совершён до зачисления денег на счёт «Шуантин», а из строки 956 после него.
 - [Страница 07](assets/folio/07.webp?raw=1) · Крупнейший отдельный платёж получила «Чжаодао». По общей сумме лидирует «Чжэтай» с двумя платежами.
 - [Страница 08](assets/folio/08.webp?raw=1) · После восьмого платежа сумма выплат достигла 380 710,07 юаня и впервые превысила сумму поступления.
 - [Страница 09](assets/folio/09.webp?raw=1) · После зачисления на девять счетов перечислили 522 597,86 юаня. Доля первых трёх составила 58,65 %.
 - [Страница 10](assets/folio/10.webp?raw=1) · Два периода расчёта. У «Тинсю» учитываются все выплаты за период, у «Шуантин» только платежи после поступления.

**Книга Excel · 8 листов** · <a href="assets/workbook-window.webp?raw=1">В рабочем пространстве</a>

<p align="center"><a href="assets/folio/summary.webp?raw=1"><img src="assets/folio/summary.webp" alt="Первая страница книги. Отдельные разделы показывают операции по двум счетам, платежи до и после перевода и суммы по получателям с номерами строк." width="1200"></a></p>

**Доска Canvas · 35 узлов** · <a href="assets/board-window.webp?raw=1">В рабочем пространстве</a>

<p align="center"><a href="assets/folio/board.webp?raw=1"><img src="assets/folio/board.webp" alt="Вся доска. Стрелки между счетами показывают платежи, а отдельные линии связывают выводы с документами для проверки." width="1200"></a></p>

</details>

## От ссылки в Wiki к первоисточнику

От списка операций «Тинсю» три ссылки ведут к слайду 8. После восьмого платежа «Шуантин» с момента зачисления сумма выплат впервые превысила сумму поступления.

<p align="center"><a href="assets/references.webp"><picture><source media="(prefers-reduced-motion: no-preference)" srcset="assets/references-motion.webp"><img src="assets/references.webp" alt="На графе знаний выделены четыре записи. Сводка операций связана с хронологией, затем с восьмым платежом и графиком выплат нарастающим итогом." width="1200"></picture></a></p>

<p align="center"><sub>Локальный просмотр без редактирования. Заметки составлены вручную, а линии на графе знаний обозначают ссылки на источники.<br><a href="assets/references.webp?raw=1">Кадр&nbsp;в&nbsp;полном&nbsp;размере</a> &ensp; <a href="assets/references-motion.webp?raw=1">Смотреть&nbsp;анимацию</a> &ensp; <a href="assets/timeline-note.webp?raw=1">Прочитать&nbsp;заметку</a> &ensp; <a href="assets/reference-page.webp?raw=1">График&nbsp;на&nbsp;слайде&nbsp;8</a></sub></p>

Установите движок базы знаний и настройте необходимые модели, чтобы искать по материалам дела и проверять источники по ссылкам из Wiki.

Если ссылка однозначно указывает на строку или ячейку, откройте её. Иначе сверьтесь с исходным файлом. Общая библиотека служит для справки. Пересказ в Wiki не является независимым подтверждением исходного документа. <a href="../../docs/knowledge/background-lookup.md">Проверка ссылок</a>

<details>
<summary>Проверка источников в базе знаний и Wiki</summary>

<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="assets/figures/ru/wiki-dark.svg"><img src="assets/figures/ru/wiki.svg" width="710" alt="Ссылка из Wiki открывает строку или ячейку, если их можно однозначно определить. В остальных случаях она ведёт к файлу."></picture></p>

</details>

## Другие примеры работы

В следующих примерах использованы другие вымышленные выписки. Счета и суммы в них не связаны с показанными в фильме.

<details>
<summary>Agent · Сверка расходов с выпиской</summary>

<p align="center"><a href="assets/conversation.mp4?raw=1"><img src="assets/north.webp" alt="Всё окно FundsTrace. Слева бирюзовая стрелка отмечает выбранную связь. Справа в ответе агента указаны время, суммы и номера исходных строк двух переводов." width="1200"></a></p>

<p align="center"><sub>Китайский интерфейс · Учебная выписка · Три вопроса и ответа по сценарию<br><a href="assets/north.webp?raw=1">Открыть оригинал</a> &nbsp;·&nbsp; <a href="assets/conversation.mp4?raw=1">Посмотреть три вопроса и ответа · 42 с</a> &nbsp;·&nbsp; <a href="film.ru.md#agent">Прочитать описание сцен</a></sub></p>

Сложите суммы в строках 8 и 11 выписки. Получится ровно столько, сколько в итоговом счёте, — 12 430,86 + 1 860,79 = 14 291,65 юаня.

<p><a href="samples/北仓运费.csv?raw=1">22 операции (CSV)</a> &nbsp;·&nbsp; <a href="samples/review.docx?raw=1">Заключение (Word)</a> &nbsp;·&nbsp; <a href="samples/review.canvas?raw=1">Схема сверки (Canvas)</a> &nbsp;·&nbsp; <a href="samples/briefing.pptx?raw=1">Три слайда (PPT)</a></p>

Образцы на китайском языке. Заключение, схему и слайды подготовили заранее по одной вымышленной выписке.

</details>

<details>
<summary>От ссылки в Wiki к первоисточнику</summary>

<p align="center"><a href="assets/library.mp4?raw=1"><img src="assets/library.webp" alt="В заметке о сверке перевозок за апрель приведены два платежа и разница в суммах. Справа видны связанные записи." width="1200"></a></p>

<p align="center"><sub>Входят ли погрузка и разгрузка в ночной тариф? Ссылка ведёт к исходному приложению с тарифами. В автономном режиме чтения показаны записи, составленные вручную по семи вымышленным документам.<br><a href="assets/library.mp4?raw=1">Перейти от ссылки к документу · 35 с</a> &nbsp;·&nbsp; <a href="assets/library.webp?raw=1">Открыть оригинал</a> &nbsp;·&nbsp; <a href="assets/library-links.webp?raw=1">Открыть граф знаний</a> &nbsp;·&nbsp; <a href="assets/library-source.webp?raw=1">Открыть тарифы</a></sub></p>

<details>
<summary>От рейса 22 апреля до итогового счёта</summary>

Машина выехала ночью, а получатель расписался на следующий день. По какой дате определяют тариф?

<p align="center"><a href="assets/note-link.webp?raw=1"><img src="assets/note-link.webp" alt="Редактор предлагает ссылку на статью о документах, подписанных после полуночи." width="1200"></a></p>

<p align="center"><sub>Введите <code>[[跨日</code> в заметке о сверке и выберите статью о приёмке после полуночи.<br><a href="assets/note-saved.webp?raw=1">Прочитать сохранённую заметку</a></sub></p>

В этом договоре важно время выезда. Команда «查关联» в графе знаний показывает путь от записи о дополнительном рейсе до итогового счёта за три шага.

<p align="center"><a href="assets/citations.mp4?raw=1"><img src="assets/note-path.webp" alt="Три ссылки связывают запись о рейсе, сводку двух рейсов, заметку о сверке и резюме итогового счёта." width="1200"></a></p>

<p align="center"><sub>Стрелки указывают направление ссылок. Кадры всего окна в порядке действий. Тестовая программа сохраняет заметку с вымышленными данными в отдельный файл и заново открывает его для проверки ссылок.<br><a href="assets/citations.mp4?raw=1">Заметка и три ссылки · 24 с</a> &nbsp;·&nbsp; <a href="assets/note-path.webp?raw=1">Открыть оригинал</a> &nbsp;·&nbsp; <a href="film.ru.md#notes">Прочитать описание сцен</a></sub></p>

</details>

</details>

<details>
<summary>Какие переводы объединяет линия?</summary>

<p align="center"><a href="assets/follow.mp4?raw=1"><img src="assets/trace.webp" alt="На стрелке от заказчика к перевозчику открыто круговое меню. Выделена команда проверки последующих списаний." width="1200"></a></p>

<p align="center"><sub>Щёлкните правой кнопкой по счёту, чтобы увидеть операции, или по стрелке, чтобы проверить последующие списания. Куда пошли 12 430,86 юаня, пока неясно. Жёлтая точка открывает записи для проверки.<br><a href="assets/follow.mp4?raw=1">Проследить платёж через контекстное меню · 42 с</a> &nbsp;·&nbsp; <a href="assets/trace.webp?raw=1">Открыть оригинал</a> &nbsp;·&nbsp; <a href="assets/inquiry.webp?raw=1">Меню счёта</a> &nbsp;·&nbsp; <a href="assets/outbound.webp?raw=1">Записи для проверки</a></sub></p>

<details>
<summary>Посмотреть исходную строку</summary>

<p align="center"><a href="assets/direction.webp?raw=1"><img src="assets/direction.webp" alt="В полном окне выделена связь. Справа показаны два соответствующих ей перевода." width="1200"></a></p>

<p align="center"><sub>Переводы в одном направлении можно проверить по отдельности, не закрывая граф.</sub></p>

<p align="center"><a href="assets/original.webp?raw=1"><img src="assets/original.webp" alt="В окне исходной записи видны имя файла, лист, номер строки и признак списания или зачисления." width="1200"></a></p>

<p align="center"><sub>В строке 8 файла 北仓运费.csv указаны 12 430,86 юаня за регулярные рейсы в апреле и номер сверки DZ-2604-17.</sub></p>

</details>

</details>

<details>
<summary>Кто платил на этот счёт и куда с него переводили деньги?</summary>

Дважды щёлкните по счёту, чтобы оставить на схеме только его прямые связи. Включите размещение по уровням вдоль потока средств и раздвиньте группы счетов, чтобы суммы и номера было легче читать.

<p align="center"><a href="assets/coast.mp4?raw=1"><img src="assets/coast.webp" alt="Восемь счетов. К счёту 岸桥配送 идут четыре стрелки, от него отходят три. Бирюзовая стрелка указывает на 翰园物流." width="1200"></a></p>

<p align="center"><sub>Выбран один из 128 вымышленных счетов. Слева — четыре плательщика, справа — три получателя.<br><a href="assets/coast.mp4?raw=1">Посмотреть работу со схемой · 27 с</a> &nbsp;·&nbsp; <a href="assets/coast.webp?raw=1">Открыть оригинал</a> &nbsp;·&nbsp; <a href="assets/shore.webp?raw=1">Показать все 128 счетов</a></sub></p>

</details>

<details>
<summary>Кому заплатили оба получателя?</summary>

Со счёта FT-3917 деньги поступили на FT-8046 и FT-9381. Позже с обоих счетов были переводы на FT-8603. В строке 16 указано 3 340,96 юаня, в строке 18 — 4 240,27 юаня.

<p align="center"><a href="assets/meeting.mp4?raw=1"><img src="assets/warehouse-centre.webp" alt="В центре FT-8603. Две стрелки слева показывают поступления на 3 340,96 и 4 240,27 юаня. Справа отдельная стрелка для исходящих платежей." width="1200"></a></p>

<p align="center"><sub>Пять двойных щелчков на графе перевозок. Два перехода по стрелкам, ещё два в обратном направлении до FT-3917.<br><a href="assets/meeting.mp4?raw=1">Пять двойных щелчков · 26 с</a> &nbsp;·&nbsp; <a href="assets/warehouse-centre.webp?raw=1">Открыть оригинал</a></sub></p>

<details>
<summary>Сверить четыре стрелки с выпиской</summary>

<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="assets/figures/ru/fork-dark.svg"><img src="assets/figures/ru/fork.svg" width="596" alt="Схема платежей в юанях. Со счёта FT-3917 перечислили 14 291,65 на FT-8046 и 5 100,10 на FT-9381. С этих счетов на FT-8603 поступили 3 340,96 и 4 240,27 соответственно."></picture></p>

<p align="center"><sub>Четыре направления переводов из учебной выписки. Суммы в юанях. Золотым кольцом отмечен общий получатель.</sub></p>

Посмотреть с трёх других счетов &nbsp; <a href="assets/warehouse-origin.webp?raw=1">FT-3917</a> &nbsp;·&nbsp; <a href="assets/warehouse-in.webp?raw=1">FT-8046</a> &nbsp;·&nbsp; <a href="assets/warehouse-out.webp?raw=1">FT-9381</a>

</details>

Связность пути сама по себе не доказывает, что через все счета прошли одни и те же средства, и не определяет назначение платежей.

Воспроизведите операции по времени. Поиск циклов покажет пути, которые возвращаются к исходному счёту.

<p align="center"><a href="assets/chronology.webp?raw=1"><picture><source media="(prefers-reduced-motion: no-preference)" srcset="assets/chronology.webp"><img src="assets/dates.webp" alt="Полное окно при воспроизведении операций. При наступлении времени очередного перевода он добавляется на граф." width="1200"></picture></a></p>

<p align="center"><sub>Воспроизведите платежи по времени, чтобы увидеть порядок появления связей.<br><a href="assets/dates.webp?raw=1">Снимок в полном размере</a> &nbsp;·&nbsp; <a href="assets/chronology.webp?raw=1">Воспроизвести по времени · 4,4 с</a></sub></p>

Поиск путей и циклов ограничен областью поиска, числом переходов и максимальным количеством результатов.

</details>

<details>
<summary>Что попадёт в экспорт?</summary>

- Графы в PNG, PDF и интерактивном HTML отражают текущий вид.
- В Excel попадают все операции, отслеженные на этом холсте, в том числе переводы по скрытым связям.
- Для отчёта HTML по всему делу программа заново выполняет расчёт с параметрами последнего успешного анализа.

<p align="center"><a href="assets/scope.mp4?raw=1"><img src="assets/scope.webp" alt="В окне экспорта PNG показаны 11 из 16 счетов и 11 из 17 связей после фильтрации." width="1200"></a></p>

<p align="center"><sub>На графе с фильтром по 9 мая включительно видно 15 операций. В Excel попадут все 22 операции, отслеживаемые на этом холсте.<br><a href="assets/scope.mp4?raw=1">Сравнить варианты экспорта · 25 с</a> &nbsp;·&nbsp; <a href="assets/scope.webp?raw=1">Открыть оригинал</a> &nbsp;·&nbsp; <a href="assets/interval.webp?raw=1">Период</a> &nbsp;·&nbsp; <a href="assets/workbook.webp?raw=1">Состав выгрузки Excel</a></sub></p>

Перед передачей файла проверьте конфиденциальные поля и операции по скрытым связям. <a href="../../docs/workspace-guide.md">Рабочее пространство</a>

</details>

Для каждого холста можно сохранить свои группы счетов, примечания и расположение элементов. <a href="../../docs/workspace-guide.md">Рабочее пространство</a>

Китайский интерфейс записан на вымышленных данных в приложении, запущенном из исходного кода FundsTrace 0.2.1. Версия установщика указана в разделе Releases на GitHub. <a href="film.ru.md">Все видео и описания</a>

## Работа в Windows

<p><a href="https://fundstrace.cn/download.html">Загрузка для Windows</a> &nbsp;·&nbsp; <a href="https://github.com/Eysn0130/FundsTrace/releases/latest">Последний выпуск</a> &nbsp;·&nbsp; <a href="https://fundstrace.cn/download.html#hardware">Системные требования</a> &nbsp;·&nbsp; <a href="../../docs/desktop-delivery.md">Установка и обновление</a></p>

Сверьте требования для Windows x64 на официальном сайте, затем выберите установщик в разделе Releases на GitHub. Если установщик без подписи, до запуска проверьте его происхождение и контрольную сумму.

Перед обновлением закройте программу и сделайте резервную копию каталога данных и оригиналов. Версия 0.2.1 использует отдельный каталог <code>data-v2</code>. Дела из старого каталога <code>data</code> автоматически не переносятся.

Дела хранятся на компьютере. Загруженные оригиналы не включаются в архив <code>.fundcase</code>. Сохраните их отдельно. Для импорта и отслеживания модели не нужны. Для локальных вычислений их можно скачать отдельно или импортировать без подключения к сети. <a href="https://fundstrace.cn/docs.html#data">Данные и резервные копии</a>

## Один перевод в двух выписках

Соберите выписки банков и платёжных сервисов в Excel, CSV или поддерживаемых форматах PDF. Сверьте столбцы с датой и временем, номером счёта, суммой и направлением операции.

Когда подтверждено, что списание и зачисление относятся к одному переводу, FundsTrace учитывает его один раз и сохраняет обе исходные записи. Остальные записи учитываются раздельно. Суммы рассчитываются отдельно для каждой валюты.

<p><a href="../../docs/import-lifecycle.md">Импорт и восстановление</a> &nbsp;·&nbsp; <a href="../../docs/money-contract.md">Суммы и валюты</a></p>

На сайте есть отдельная учебная выписка с 12 вымышленными операциями. Откройте стрелку, которая объединяет несколько переводов, и сверьте каждый с исходной строкой.

<p><a href="https://fundstrace.cn/docs.html#examples">Пройти упражнение</a> &nbsp;·&nbsp; <a href="https://fundstrace.cn/assets/fundstrace-synthetic.csv">Скачать учебную выписку в CSV</a></p>

<details>
<summary>Как проверить результат упражнения?</summary>

Импортируйте только один файл. На полном графе 7 счетов и 8 направленных связей. Выберите стрелку от SYN-C001 к SYN-F001. Сумма по строкам 6 и 10 составляет 162 500,50 юаня. Всего на SYN-F001 поступило четыре платежа на 437 501,00 юаня.

<p><a href="../../docs/examples/harbor-path/fundstrace-synthetic.xlsx?raw=1">Та же выписка в XLSX</a> &nbsp;·&nbsp; <a href="../../docs/examples/harbor-path/README.md">Пошаговая инструкция и примеры экспорта</a></p>

</details>

## Когда в схеме 2+1 нужна перепроверка?

Сначала программа по правилам определяет назначение столбцов, проверяет, относятся ли две записи к одному переводу, и выясняет, куда направлены средства.

При включённой схеме 2+1 две локальные модели независимо оценивают нерешённые вопросы, для которых есть оригинал и выполнены условия проверки. При расхождении оценок или низкой уверенности DeepSeek Harness может организовать перепроверку.

<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="assets/figures/ru/review-dark.svg"><img src="assets/figures/ru/review.svg" width="680" alt="Две модели независимо дают оценку. При необходимости проводится дополнительная проверка. Результат принимается только после сверки с оригиналом."></picture></p>

Прежде чем принять результат, программа должна заново прочитать и проверить оригинал. Нерешённые вопросы передаются человеку.

Работа 2+1 зависит от сборки для Windows, локальных моделей и настроек среды. В исходной конфигурации версии 0.2.1 для Windows проверка в изолированной среде по умолчанию выключена. <a href="../../docs/decision-acceptance.md">Условия перепроверки</a>

## Как FundsTrace работает локально

<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="assets/figures/ru/layers-dark.svg"><img src="assets/figures/ru/layers.svg" width="760" alt="Electron управляет окном и локальной службой. Интерфейс обращается к службе Python через FastAPI. Данные дела хранятся в DuckDB отдельно от исходных файлов."></picture></p>

<p align="center"><sub>Приложение и локальные данные</sub></p>

- <a href="https://www.electronjs.org/">Electron</a> управляет окнами и локальной службой Python. <a href="https://g6.antv.antgroup.com/">G6</a> рисует связи между счетами, а панели дел и импорта работают на <a href="https://react.dev/">React</a>.
- <a href="https://fastapi.tiangolo.com/">FastAPI</a> предоставляет API для работы с делами. <a href="https://duckdb.org/">DuckDB</a> хранит данные. Модули на <a href="https://rust-lang.org/">Rust</a> обрабатывают часть ячеек XLSX, кодируют и декодируют временные данные импорта.
- За локальный запуск моделей отвечает <a href="https://github.com/ggml-org/llama.cpp">llama.cpp</a>. База знаний использует <a href="https://github.com/Tencent/WeKnora">WeKnora</a> Lite.
- В основе помощника лежит <a href="https://github.com/deepseek-ai/deepseek-harness">DeepSeek Harness</a> (DSH). Плагин холста предоставляет инструкции по проверке через Skills и инструменты чтения данных дела через MCP.

<p><a href="../../docs/evolution.md">Развитие архитектуры</a> &nbsp;·&nbsp; <a href="../../docs/api-contract.md">Контракт API</a> &nbsp;·&nbsp; <a href="../../THIRD_PARTY_NOTICES.md">Уведомления третьих лиц</a></p>

<details>
<summary>Исходники и документация</summary>

<p><a href="../../design-qa.md">Проверка интерфейса</a> &nbsp;·&nbsp; <a href="../../docs/performance.md">Измерение производительности</a> &nbsp;·&nbsp; <a href="../../docs/brand/README.md">Фирменные материалы</a> &nbsp;·&nbsp; <a href="../../docs/source-boundaries.md">Исходный код и границы данных</a> &nbsp;·&nbsp; <a href="../../CONTRIBUTING.md">Правила участия</a></p>

**Запуск из исходников на тестовых данных**

В оболочке POSIX в корне репозитория используйте Python 3.11, Node 22.22.1 и uv. Откройте локальный адрес из терминала. При выходе по Ctrl+C временные данные удаляются.

~~~sh
uv venv --python 3.11
uv pip sync requirements-dev.lock
npm --prefix frontend ci
npm --prefix frontend run build
.venv/bin/python scripts/preview_synthetic.py
~~~

</details>

## Как помочь проекту

Программа неверно распознала столбец? В руководстве есть неясное место? Расскажите нам об этом.

- <a href="https://github.com/Eysn0130/FundsTrace/issues">Сообщить о проблеме</a> · Укажите операционную систему, версию программы, шаги для воспроизведения, ожидаемый и фактический результат. Приложите только минимальный набор вымышленных данных. Не присылайте реальные операции, оригиналы, ключи доступа и локальные каталоги данных.
- <a href="../../CONTRIBUTING.md">Правила участия</a> · Перед изменением кода изучите правила участия и ограничения на работу с исходниками и данными. Решайте одну задачу за раз, прикладывайте тесты и результаты проверок. Для внешних вкладов необходимо отдельно подтвердить объём предоставляемых прав. <a href="../../docs/source-boundaries.md">Исходный код и границы данных</a>

Спасибо всем, кто воспроизводит ошибки, проверяет форматы выписок, улучшает код и делает документацию понятнее.

<a href="https://github.com/Eysn0130/FundsTrace/graphs/contributors">Участники на GitHub</a> &nbsp; <a href="#star-history"><picture><source media="(prefers-color-scheme: dark)" srcset="assets/star-link-dark.svg"><img src="assets/star-link.svg" width="173" alt="Динамика звёзд"></picture></a>

## Лицензия

Исходный код FundsTrace доступен на условиях «循迹 FundsTrace 社区使用与源码许可协议 1.0». Приоритет имеет китайский оригинал. Личное обучение, исследования и личный некоммерческий анализ бесплатны. По общим условиям испытание или использование в организации, коммерческое применение и онлайн-сервисы для третьих лиц требуют предварительного письменного разрешения.

При распространении изменённой версии необходимо сохранить уведомления и опубликовать весь соответствующий исходный код. Прежние разрешения MIT, права третьих лиц и особые разрешения остаются в силе.

<p><a href="../../LICENSE">Оригинал на китайском и справочный перевод на английский</a> &nbsp;·&nbsp; <a href="../../docs/licensing.en.md">Условия и контакты по лицензии</a> &nbsp;·&nbsp; <a href="../../THIRD_PARTY_NOTICES.md">Уведомления третьих лиц</a> &nbsp;·&nbsp; <a href="share.md#ru">Поделиться FundsTrace</a></p>

## Star History

<p align="center"><a href="https://www.star-history.com/#Eysn0130/FundsTrace&amp;Date"><picture><source media="(prefers-color-scheme: dark)" srcset="assets/stars-dark.svg"><img src="assets/stars.svg" width="580" alt="Число звёзд на GitHub в 2026 году. 1 ноября — 3, 1 декабря — 6, 29 декабря — 7."></picture></a></p>

<p align="center"><sub>Три публичных замера. Линия соединяет только точки наблюдений. <a href="https://www.star-history.com/#Eysn0130/FundsTrace&amp;Date">Открыть в Star History</a></sub></p>
