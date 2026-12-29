<p align="center"><a href="../README.md">🇨🇳&#160;简&#8288;体&#8288;中&#8288;文</a> &thinsp;<a href="README.en.md">🇺🇸&#160;English</a> &thinsp;<a href="README.ja.md">🇯🇵&#160;日&#8288;本&#8288;語</a> &thinsp;<a href="README.fr.md">🇫🇷&#160;Français</a> &thinsp;<strong>🇷🇺&#160;Русский</strong> &thinsp;<a href="README.pt-BR.md">🇧🇷&#160;Português</a> &thinsp;<a href="README.ko.md">🇰🇷&#160;한&#8288;국&#8288;어</a> &thinsp;<a href="README.zh-TW.md">🇹🇼&#160;繁&#8288;體&#8288;中&#8288;文</a></p>

<h1 align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="assets/title-dark.webp"><img src="assets/title.webp" width="1200" alt="循迹 FundsTrace"></picture></h1>

<p align="center"><strong>Проследите путь платежей на своём компьютере и сверьте их с исходной выпиской.</strong></p>

<p align="center"><a href="https://fundstrace.cn/"><strong>Сайт</strong></a> &thinsp;<a href="https://fundstrace.cn/download.html"><strong>Windows</strong></a> &thinsp;<a href="https://fundstrace.cn/docs.html"><strong>Справка</strong></a> &thinsp;<a href="assets/conversation.mp4?raw=1"><strong>Обзор</strong></a></p>

<p align="center"><a href="assets/north.webp"><img src="assets/north-desktop.webp" alt="Всё окно FundsTrace. Слева бирюзовая стрелка отмечает выбранную связь. Справа в ответе агента указаны время, суммы и номера исходных строк двух переводов." width="1200"></a></p>

<p align="center"><sub>Одна стрелка объединяет два платежа за перевозку. Агент указывает строки выписки и проверяет, откуда в черновике счёта взялись лишние 320 юаней.<br>Запись китайского интерфейса с вымышленными данными. Три заранее написанных ответа появляются по частям. Время на экране не отражает скорость модели.<br><a href="assets/north.webp?raw=1">Открыть оригинал</a> &nbsp;·&nbsp; <a href="assets/conversation.mp4?raw=1">Посмотреть три вопроса и ответа · 42 с</a></sub></p>

## Панель Agent рядом с графом

Не закрывая граф, попросите помощника найти операции за день, сверить сумму или показать, где искать исходную запись.

Модель выбирает запрос, а суммы рассчитывает программа. Инструменты запросов на холсте доступны только локальной модели с разрешением на чтение всего дела. В выборку могут войти операции за пределами графа.

<details>
<summary>Откройте меню команд агента и проверьте разрешения.</summary>

<p align="center"><a href="assets/commands-motion.webp?raw=1"><picture><source media="(prefers-reduced-motion: no-preference)" srcset="assets/commands-motion.webp"><img src="assets/commands.webp" alt="Полное окно с выделенной бирюзовой стрелкой на графе слева. В меню Agent справа выделены разрешения." width="1200"></picture></a></p>

<p align="center"><sub>Слева выбрана связь, справа открыто меню Agent.<br><a href="assets/commands.webp?raw=1">Снимок в полном размере</a> &nbsp;·&nbsp; <a href="assets/commands-motion.webp?raw=1">Запись действий</a></sub></p>

<p align="center"><a href="assets/askdraft.webp?raw=1"><picture><source media="(prefers-reduced-motion: no-preference)" srcset="assets/askdraft.webp"><img src="assets/agent.webp" alt="Слева выбрана связь. Справа открывают Agent и набирают вопрос, не отправляя его." width="1200"></picture></a></p>

<p align="center"><sub>Режим «Только просмотр» выбран вручную. Вопрос остался в черновике.<br><a href="assets/agent.webp?raw=1">Снимок в полном размере</a> &nbsp;·&nbsp; <a href="assets/askdraft.webp?raw=1">Запись действий</a></sub></p>

</details>

> По умолчанию у помощника полный доступ, в том числе к локальным файлам и сети. Внешние модели, плагины и службы MCP могут передавать данные за пределы компьютера. До включения проверьте разрешения, получателя и состав данных.

<p><a href="../../docs/case-database-tools.md">Доступ к данным дела</a> &nbsp;·&nbsp; <a href="../../desktop/harness/policy/README.md">Разрешения помощника</a></p>

## Какие переводы объединяет линия?

Стрелка идёт от счёта плательщика к счёту получателя. Выберите линию и нажмите Enter. Рядом с графом появятся количество переводов, общая сумма и список операций.

<p align="center"><a href="assets/follow.mp4?raw=1"><img src="assets/trace.webp" alt="На стрелке от заказчика к перевозчику открыто круговое меню. Выделена команда проверки последующих списаний." width="1200"></a></p>

<p align="center"><sub>Щёлкните правой кнопкой по счёту, чтобы увидеть операции, или по стрелке, чтобы проверить последующие списания. Куда пошли 12 430,86 юаня, пока неясно. Жёлтая точка открывает записи для проверки.<br><a href="assets/follow.mp4?raw=1">Проследить платёж через контекстное меню · 42 с</a> &nbsp;·&nbsp; <a href="assets/trace.webp?raw=1">Открыть оригинал</a> &nbsp;·&nbsp; <a href="assets/inquiry.webp?raw=1">Меню счёта</a> &nbsp;·&nbsp; <a href="assets/outbound.webp?raw=1">Записи для проверки</a></sub></p>

В разделе «追踪核对» откройте «明细», чтобы сверить имя файла, номер строки и исходные значения полей.

<details>
<summary>Посмотреть исходную строку</summary>

<p align="center"><a href="assets/direction.webp?raw=1"><img src="assets/direction.webp" alt="В полном окне выделена связь. Справа показаны два соответствующих ей перевода." width="1200"></a></p>

<p align="center"><sub>Переводы в одном направлении можно проверить по отдельности, не закрывая граф.</sub></p>

<p align="center"><a href="assets/original.webp?raw=1"><img src="assets/original.webp" alt="В окне исходной записи видны имя файла, лист, номер строки и признак списания или зачисления." width="1200"></a></p>

<p align="center"><sub>В строке 8 файла 北仓运费.csv указаны 12 430,86 юаня за регулярные рейсы в апреле и номер сверки DZ-2604-17.</sub></p>

</details>

## Где потоки расходятся и сходятся

Следуйте по стрелкам, чтобы увидеть, куда разошлись платежи. Двигайтесь в обратном направлении, чтобы найти источники поступлений на один счёт.

<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="assets/branches-dark.svg"><img src="assets/branches.svg" width="710" alt="Со счёта A идут платежи на B и C. С обоих счетов идут переводы на D. Стрелки обозначают только направление платежа."></picture></p>

<p align="center"><sub>Направление платежей · Разветвление и схождение</sub></p>

Воспроизведите операции по времени. Поиск циклов покажет пути, которые возвращаются к исходному счёту.

<p align="center"><a href="assets/chronology.webp?raw=1"><picture><source media="(prefers-reduced-motion: no-preference)" srcset="assets/chronology.webp"><img src="assets/dates.webp" alt="Полное окно при воспроизведении операций. При наступлении времени очередного перевода он добавляется на граф." width="1200"></picture></a></p>

<p align="center"><sub>Воспроизведите платежи по времени, чтобы увидеть порядок появления связей.<br><a href="assets/dates.webp?raw=1">Снимок в полном размере</a> &nbsp;·&nbsp; <a href="assets/chronology.webp?raw=1">Запись действий</a></sub></p>

Связность пути сама по себе не доказывает, что через все счета прошли одни и те же средства, и не определяет назначение платежей. Поиск путей и циклов ограничен областью поиска, числом переходов и максимальным количеством результатов.

<details>
<summary>Другие снимки окна целиком</summary>

<p align="center"><a href="assets/overview.webp?raw=1"><img src="assets/overview.webp" alt="Полное окно FundsTrace. Слева список операций, справа граф со стрелками между счетами." width="1200"></a></p>

<p align="center"><sub>Сопоставьте операции слева с графом счетов справа.</sub></p>

<p align="center"><a href="assets/hero.webp?raw=1"><img src="assets/hero.webp" alt="Полное окно FundsTrace. Слева направо потоки расходятся и сходятся. Бирюзовая стрелка отмечает выбранную связь." width="1200"></a></p>

<p align="center"><sub>Толщина линии зависит от суммы. Бирюзовый цвет отмечает выбранную связь.</sub></p>

Для каждого холста можно сохранить свои группы счетов, примечания и расположение элементов. <a href="../../docs/workspace-guide.md">Рабочее пространство</a>

</details>

## Один перевод в двух выписках

Соберите выписки банков и платёжных сервисов в Excel, CSV или поддерживаемых форматах PDF. Сверьте столбцы с датой и временем, номером счёта, суммой и направлением операции.

Когда подтверждено, что списание и зачисление относятся к одному переводу, FundsTrace учитывает его один раз и сохраняет обе исходные записи. Остальные записи учитываются раздельно. Суммы рассчитываются отдельно для каждой валюты.

<details>
<summary>Сверьте каждое распознанное поле с заголовком в выписке.</summary>

<p align="center"><a href="assets/reception.webp?raw=1"><img src="assets/reception.webp" alt="В окне результатов импорта рядом видны заголовки исходных столбцов, распознанные поля и исходные значения." width="1200"></a></p>

<p align="center"><sub>Сверьте каждое распознанное поле с заголовком в выписке.</sub></p>

<p align="center"><a href="assets/register.webp?raw=1"><img src="assets/register.webp" alt="В окне дела и импорта по строкам перечислены счета, время операций, направления и суммы." width="1200"></a></p>

<p align="center"><sub>В таблице для каждого перевода сохраняется признак зачисления или списания.</sub></p>

</details>

<p><a href="../../docs/import-lifecycle.md">Импорт и восстановление</a> &nbsp;·&nbsp; <a href="../../docs/money-contract.md">Суммы и валюты</a></p>

## От ссылки в Wiki к первоисточнику

Установите движок базы знаний и настройте необходимые модели, чтобы искать по материалам дела и проверять источники по ссылкам из Wiki.

<p align="center"><a href="assets/library.mp4?raw=1"><img src="assets/library.webp" alt="В заметке о сверке перевозок за апрель приведены два платежа и разница в суммах. Справа видны связанные записи." width="1200"></a></p>

<p align="center"><sub>Входит ли погрузка в ночной тариф? Ссылка ведёт к исходному приложению с тарифами. В автономном режиме чтения показаны записи, составленные вручную по семи вымышленным документам.<br><a href="assets/library.mp4?raw=1">Перейти от ссылки к документу · 35 с</a> &nbsp;·&nbsp; <a href="assets/library.webp?raw=1">Открыть оригинал</a> &nbsp;·&nbsp; <a href="assets/library-links.webp?raw=1">Открыть граф знаний</a> &nbsp;·&nbsp; <a href="assets/library-source.webp?raw=1">Открыть тарифы</a></sub></p>

Если ссылка однозначно указывает на строку или ячейку, откройте её. Иначе сверьтесь с исходным файлом. Общая библиотека служит для справки. Пересказ в Wiki не является независимым подтверждением исходного документа. <a href="../../docs/knowledge/background-lookup.md">Проверка ссылок</a>

<details>
<summary>Проверка источников в базе знаний и Wiki</summary>

<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="assets/figures/ru/wiki-dark.svg"><img src="assets/figures/ru/wiki.svg" width="710" alt="Ссылка из Wiki открывает строку или ячейку, если их можно однозначно определить. В остальных случаях она ведёт к файлу."></picture></p>

</details>

## Когда в схеме 2+1 нужна перепроверка?

Сначала программа по правилам определяет назначение столбцов, проверяет, относятся ли две записи к одному переводу, и выясняет, куда направлены средства.

При включённой схеме 2+1 две локальные модели независимо оценивают нерешённые вопросы, для которых есть оригинал и выполнены условия проверки. При расхождении оценок или низкой уверенности DeepSeek Harness может организовать перепроверку.

<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="assets/figures/ru/review-dark.svg"><img src="assets/figures/ru/review.svg" width="680" alt="Две модели независимо дают оценку. При необходимости проводится дополнительная проверка. Результат принимается только после сверки с оригиналом."></picture></p>

Прежде чем принять результат, программа должна заново прочитать и проверить оригинал. Нерешённые вопросы передаются человеку.

Работа 2+1 зависит от сборки для Windows, локальных моделей и настроек среды. В исходной конфигурации версии 0.2.1 для Windows проверка в изолированной среде по умолчанию выключена. <a href="../../docs/decision-acceptance.md">Условия перепроверки</a>

## Что попадёт в экспорт?

- Графы в PNG, PDF и интерактивном HTML отражают текущий вид.
- В Excel попадают все операции, отслеженные на этом холсте, в том числе переводы по скрытым связям.
- Для отчёта HTML по всему делу программа заново выполняет расчёт с параметрами последнего успешного анализа.

<p align="center"><a href="assets/scope.mp4?raw=1"><img src="assets/scope.webp" alt="В окне экспорта PNG показаны 11 из 16 счетов и 11 из 17 связей после фильтрации." width="1200"></a></p>

<p align="center"><sub>На графе с фильтром по 9 мая включительно видно 15 операций. В Excel попадут все 22 операции, отслеживаемые на этом холсте.<br><a href="assets/scope.mp4?raw=1">Сравнить варианты экспорта · 25 с</a> &nbsp;·&nbsp; <a href="assets/scope.webp?raw=1">Открыть оригинал</a> &nbsp;·&nbsp; <a href="assets/interval.webp?raw=1">Период</a> &nbsp;·&nbsp; <a href="assets/workbook.webp?raw=1">Состав выгрузки Excel</a></sub></p>

Перед передачей файла проверьте конфиденциальные поля и операции по скрытым связям. <a href="../../docs/workspace-guide.md">Рабочее пространство</a>

Китайский интерфейс записан в режиме просмотра на вымышленных данных из исходников 0.2.1. Доступные для установки версии перечислены на странице загрузки.

## Работа в Windows

<p><a href="https://fundstrace.cn/download.html">Скачать для Windows</a> &nbsp;·&nbsp; <a href="https://github.com/Eysn0130/FundsTrace/releases/latest">Опубликованные версии</a> &nbsp;·&nbsp; <a href="https://fundstrace.cn/download.html#hardware">Системные требования</a> &nbsp;·&nbsp; <a href="../../docs/desktop-delivery.md">Установка и обновление</a></p>

На странице загрузки указаны опубликованные версии для Windows x64 и системные требования. Если установщик без подписи, до запуска проверьте его происхождение и контрольную сумму.

Перед обновлением закройте программу и сделайте резервную копию каталога данных и оригиналов. Версия 0.2.1 использует отдельный каталог <code>data-v2</code>. Дела из старого каталога <code>data</code> автоматически не переносятся.

Дела хранятся на компьютере. Загруженные оригиналы не включаются в архив <code>.fundcase</code>. Сохраните их отдельно. Для импорта и отслеживания модели не нужны. Для локальных вычислений их можно скачать отдельно или импортировать без подключения к сети. <a href="https://fundstrace.cn/docs.html#data">Данные и резервные копии</a>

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
