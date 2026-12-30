<p align="center"><a href="../README.md">🇨🇳&#160;简&#8288;体&#8288;中&#8288;文</a> &thinsp;<a href="README.en.md">🇺🇸&#160;English</a> &thinsp;<a href="README.ja.md">🇯🇵&#160;日&#8288;本&#8288;語</a> &thinsp;<strong>🇫🇷&#160;Français</strong> &thinsp;<a href="README.ru.md">🇷🇺&#160;Русский</a> &thinsp;<a href="README.pt-BR.md">🇧🇷&#160;Português</a> &thinsp;<a href="README.ko.md">🇰🇷&#160;한&#8288;국&#8288;어</a> &thinsp;<a href="README.zh-TW.md">🇹🇼&#160;繁&#8288;體&#8288;中&#8288;文</a></p>

<h1 align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="assets/title-dark.webp"><img src="assets/title.webp" width="1200" alt="循迹 FundsTrace"></picture></h1>

<p align="center"><strong>Analyse des transactions et suivi des flux financiers</strong><br>Sur votre PC, regroupez vos relevés sur un même graphe. Interrogez l’Agent et remontez aux opérations d’origine en suivant les liens.</p>

<p align="center"><a href="https://fundstrace.cn/"><strong>Site</strong></a> · <a href="https://fundstrace.cn/download.html"><strong>Windows</strong></a> · <a href="https://fundstrace.cn/docs.html"><strong>Guide</strong></a> · <a href="assets/panorama.mp4?raw=1"><strong>Film</strong></a></p>

<p align="center"><a href="assets/payments.webp"><picture><source media="(prefers-reduced-motion: no-preference)" srcset="assets/payments-motion.webp"><img src="assets/payments.webp" alt="Fenêtre complète de FundsTrace. À gauche, cinq flèches convergent vers Tingxiu et cinq en repartent. À droite, l’Agent affiche le montant et la part de chaque bénéficiaire." width="1200"></picture></a></p>

<p align="center"><sub>Interface en chinois · Opérations fictives · Dialogue scénarisé avec l’Agent<br><a href="assets/payments.webp?raw=1">Voir&nbsp;toute&nbsp;la&nbsp;fenêtre</a> &ensp; <a href="assets/payments-motion.webp?raw=1">Voir&nbsp;l’animation</a> &ensp; <a href="assets/analysis.mp4?raw=1">Trois&nbsp;questions&nbsp;à&nbsp;l’Agent&nbsp;·&nbsp;54&nbsp;s</a> &ensp; <a href="film.fr.md#analysis">Description&nbsp;des&nbsp;scènes</a></sub></p>

## Où va l’argent ?

Choisissez un virement dans un réseau de 1 024 comptes. Passez du côté du bénéficiaire pour voir ce qui s’est passé avant et après l’encaissement.

<p align="center"><a href="assets/panorama.mp4?raw=1"><img src="assets/opening.webp" alt="Première image du film. Une bande dorée fait ressortir un virement de 361 279,92 CNY parmi les opérations fictives." width="1200"></a></p>

<p align="center"><sub><a href="assets/panorama.mp4?raw=1">Voir&nbsp;« Où&nbsp;va&nbsp;l’argent ? »&nbsp;·&nbsp;33&nbsp;s</a> &ensp; <a href="film.fr.md#film">Description&nbsp;des&nbsp;scènes</a> &ensp; <a href="site/tracks/fr/panorama.vtt?raw=1">WebVTT</a><br>Film muet mêlant animation 3D et prises de vue de l’interface en chinois. Les opérations sont fictives, le dialogue avec l’Agent est scénarisé et les quatre fichiers ont été préparés à l’avance.</sub></p>

## Interroger l’Agent sans quitter le graphe

**Qui a reçu le plus ?** Tingxiu a effectué des virements vers cinq comptes. Les trois premiers ont reçu 1 099 814,29 CNY, soit 77,16 % du total versé.

Le 18 avril, Shuangting a reçu 361 279,92 CNY de Tingxiu. Elle a ensuite effectué 11 paiements pour un total de 522 597,86 CNY vers neuf comptes.

<p align="center"><a href="assets/recipients.webp"><picture><source media="(prefers-reduced-motion: no-preference)" srcset="assets/recipients-motion.webp"><img src="assets/recipients.webp" alt="Shuangting est au centre. Une flèche arrive de la gauche et neuf mènent aux comptes bénéficiaires. À droite figurent les trois premiers totaux et les lignes du relevé." width="1200"></picture></a></p>

<p align="center"><sub>Les trois premiers ont reçu 306 487,27 CNY, soit 58,65 % du total versé après l’encaissement. Les liens ont été sélectionnés à la main.<br><a href="assets/recipients.webp?raw=1">Image&nbsp;fixe&nbsp;en&nbsp;taille&nbsp;réelle</a> &ensp; <a href="assets/recipients-motion.webp?raw=1">Voir&nbsp;l’animation</a> &ensp; <a href="assets/analysis.mp4?raw=1">Trois&nbsp;questions&nbsp;à&nbsp;l’Agent&nbsp;·&nbsp;54&nbsp;s</a></sub></p>

**Le plus gros virement ou le plus gros total ?** Zhaodao a reçu le plus gros virement, soit 99 056,67 CNY. Si l’on regroupe les versements par compte, Zhetai passe en tête avec 110 858,56 CNY en deux fois.

La flèche va du compte émetteur au compte bénéficiaire. Sélectionnez-la et appuyez sur Entrée. Le nombre de virements, leur total et leur détail s’affichent à côté du graphe. Dans « 追踪核对 », ouvrez « 明细 » pour vérifier le nom du fichier, le numéro de ligne et les valeurs d’origine.

<p align="center"><a href="samples/S-1024.csv?raw=1">Relevé&nbsp;·&nbsp;1 202&nbsp;opérations</a> &emsp; <a href="samples/selected.csv?raw=1">Extrait&nbsp;·&nbsp;23&nbsp;opérations</a> &emsp; <a href="samples/chronology.md">Note&nbsp;chronologique</a></p>

<details>
<summary>Retrouver les lignes du relevé</summary>

Les deux fichiers sont en CNY. L’extrait conserve les numéros de ligne d’origine dans la première colonne et ne compte qu’une fois le virement entre les deux comptes.

Recherchez TW-0418-65446 dans S-1024.csv. Si l’en-tête compte pour la ligne 1, le virement se trouve à la ligne 443. Le paiement de la ligne 432 date de la veille et sort donc du calcul.

À la ligne 443, la mention 支出 indique un débit du compte de Tingxiu (亭岫联运). Pour Shuangting (霜亭仓储), le même virement est un encaissement.

Additionnez les 57 870,23 CNY de la ligne 469 et les 52 988,33 CNY de la ligne 697 pour retrouver le total reçu par Zhetai (柘台包装).

<p align="center"><a href="assets/folio/07.webp?raw=1"><img src="assets/folio/07.webp" alt="Zhaodao a reçu le plus gros virement. Avec deux paiements, Zhetai arrive en tête du classement par compte." width="1200"></a></p>

<p align="center"><sub><a href="assets/folio/07.webp?raw=1">Comparer les deux classements</a></sub></p>

</details>

La chronologie permet de délimiter les paiements à examiner. Il faut d’autres justificatifs pour établir si les fonds reçus ont servi à les régler.

<details>
<summary>Retrouver un virement parmi 1 024 comptes</summary>

<p align="center"><a href="assets/field.webp?raw=1"><img src="assets/field.webp" alt="Le canevas de FundsTrace répartit 1 024 comptes fictifs de transporteurs et de clients en cercles concentriques." width="1200"></a></p>

<p align="center"><sub>1 202 opérations · 1 024 comptes · 1 065 couples payeur-bénéficiaire</sub></p>

<p align="center"><a href="assets/junction.webp?raw=1"><img src="assets/junction.webp" alt="Au centre, 亭岫联运 reçoit des paiements de cinq comptes à gauche et en verse à cinq comptes à droite." width="1200"></a></p>

<p align="center"><sub>Suivez la flèche en haut à droite. 亭岫联运 a versé 361 279,92 CNY à 霜亭仓储. Centrez le graphe sur 霜亭仓储 et ce même virement arrive par la gauche.<br><a href="assets/relay.webp?raw=1">Voir le virement du côté du bénéficiaire</a></sub></p>

</details>

Gardez le graphe à l’écran et demandez à l’Agent de retrouver les opérations d’une journée, de vérifier un montant ou de localiser une écriture.

Le modèle choisit l’outil de recherche. Le logiciel calcule les montants. Seuls les modèles locaux autorisés à lire l’ensemble du dossier peuvent interroger les données du canevas. La recherche peut inclure des opérations absentes du graphe.

> Par défaut, l’Agent dispose de toutes les autorisations, y compris l’accès aux fichiers locaux et au réseau. Les modèles distants, les extensions et les services MCP peuvent transmettre du contenu hors de votre ordinateur. Vérifiez les autorisations, les destinataires et les données concernées avant de les activer.

<p><a href="../../docs/case-database-tools.md">Accès aux données du dossier</a> &nbsp;·&nbsp; <a href="../../desktop/harness/policy/README.md">Autorisations de l’Agent</a></p>

## Du graphe au rapport d’analyse

Le rapport expose les motifs des conclusions. Les diapositives comparent les classements, le classeur détaille les calculs et le tableau relie les deux groupes de comptes.

<p align="center"><a href="assets/briefing-window.webp"><picture><source media="(prefers-reduced-motion: no-preference)" srcset="assets/work-motion.webp"><img src="assets/briefing-window.webp" alt="Quatre onglets de fichiers surmontent l’espace de travail. La largeur des bandes de la diapositive indique les montants. La conversation avec l’Agent reste visible à droite." width="1200"></picture></a></p>

<p align="center"><sub>Ces quatre documents en chinois ont été préparés à la main, puis ouverts dans l’espace de travail de FundsTrace.<br><a href="assets/briefing-window.webp?raw=1">Image&nbsp;fixe&nbsp;en&nbsp;taille&nbsp;réelle</a> &ensp; <a href="assets/work-motion.webp?raw=1">Voir&nbsp;les&nbsp;quatre&nbsp;vues&nbsp;se&nbsp;succéder</a></sub></p>

<p align="center"><a href="samples/analysis.docx?raw=1">Rapport&nbsp;Word&nbsp;·&nbsp;8&nbsp;pages</a> &emsp; <a href="samples/concentration.pptx?raw=1">PowerPoint&nbsp;·&nbsp;10&nbsp;diapositives</a> &emsp; <a href="samples/transfers.xlsx?raw=1">Classeur&nbsp;Excel&nbsp;·&nbsp;8&nbsp;feuilles</a> &emsp; <a href="samples/connections.canvas?raw=1">Tableau&nbsp;Canvas&nbsp;·&nbsp;35&nbsp;nœuds</a></p>

<details>
<summary>Voir les pages d’origine</summary>

**Rapport Word · 8 pages** · <a href="assets/report-window.webp?raw=1">Voir dans l’espace de travail</a>

<p align="center"><a href="assets/folio/report.webp?raw=1"><img src="assets/folio/report.webp" alt="Première page du rapport. La synthèse indique la part des trois premiers comptes, un paiement antérieur et les justificatifs à vérifier." width="580"></a></p>

**PowerPoint · 10 diapositives** · <a href="assets/briefing-window.webp?raw=1">Voir dans l’espace de travail</a>

<p align="center"><a href="assets/folio/04.webp?raw=1"><img src="assets/folio/04.webp" alt="Tingxiu a reçu des fonds de cinq comptes et en a versé à cinq autres. La largeur des bandes représente les montants." width="1200"></a></p>

 - [Page 01](assets/folio/01.webp?raw=1) · Concentration des versements. Trois comptes ont reçu 77,16 % du montant total versé par Tingxiu.
 - [Page 02](assets/folio/02.webp?raw=1) · Comparaison par jour. Le 16 avril arrive en tête pour le montant, le 21 avril pour le nombre de virements.
 - [Page 03](assets/folio/03.webp?raw=1) · En additionnant les entrées et les sorties, Tingxiu arrive en tête, suivie de Shuangting.
 - [Page 04](assets/folio/04.webp?raw=1) · Tingxiu a reçu des fonds de cinq comptes et en a versé à cinq autres. La largeur des bandes représente les montants.
 - [Page 05](assets/folio/05.webp?raw=1) · Shuangting se classe deuxième sur cinq avec 361 279,92 CNY reçus.
 - [Page 06](assets/folio/06.webp?raw=1) · Qinlu a reçu deux paiements. La ligne 432 précède l’encaissement de Shuangting et la ligne 956 le suit.
 - [Page 07](assets/folio/07.webp?raw=1) · Zhaodao a reçu le plus gros virement. Avec deux paiements, Zhetai arrive en tête du classement par compte.
 - [Page 08](assets/folio/08.webp?raw=1) · Au huitième paiement, le cumul atteint 380 710,07 CNY et dépasse pour la première fois le montant reçu.
 - [Page 09](assets/folio/09.webp?raw=1) · Après l’encaissement, neuf comptes ont reçu 522 597,86 CNY. Les trois premiers en ont reçu 58,65 %.
 - [Page 10](assets/folio/10.webp?raw=1) · Deux périmètres de calcul. Tous les paiements de Tingxiu sur la période, et ceux de Shuangting après l’encaissement.

**Classeur Excel · 8 feuilles** · <a href="assets/workbook-window.webp?raw=1">Voir dans l’espace de travail</a>

<p align="center"><a href="assets/folio/summary.webp?raw=1"><img src="assets/folio/summary.webp" alt="Première page du classeur. Les mouvements des deux comptes, les paiements avant et après le virement et le classement renvoient aux lignes du relevé." width="1200"></a></p>

**Tableau Canvas · 35 nœuds** · <a href="assets/board-window.webp?raw=1">Voir dans l’espace de travail</a>

<p align="center"><a href="assets/folio/board.webp?raw=1"><img src="assets/folio/board.webp" alt="Vue complète du tableau. Les flèches de paiement entre les deux groupes de comptes se distinguent des liens vers les justificatifs." width="1200"></a></p>

</details>

## Remonter à la source depuis le Wiki

Trois liens relient les opérations de Tingxiu à la diapositive 8. C’est au huitième paiement de Shuangting après l’encaissement que le cumul des versements dépasse pour la première fois le montant reçu.

<p align="center"><a href="assets/references.webp"><picture><source media="(prefers-reduced-motion: no-preference)" srcset="assets/references-motion.webp"><img src="assets/references.webp" alt="Quatre entrées se détachent sur le graphe des connaissances, du périmètre des opérations à la chronologie, puis au huitième paiement et au graphique des montants cumulés." width="1200"></picture></a></p>

<p align="center"><sub>Vue hors ligne en lecture seule. Les notes sont rédigées à la main. Les liens du graphe des connaissances représentent des citations.<br><a href="assets/references.webp?raw=1">Image&nbsp;fixe&nbsp;en&nbsp;taille&nbsp;réelle</a> &ensp; <a href="assets/references-motion.webp?raw=1">Voir&nbsp;l’animation</a> &ensp; <a href="assets/timeline-note.webp?raw=1">Lire&nbsp;la&nbsp;note</a> &ensp; <a href="assets/reference-page.webp?raw=1">Voir&nbsp;le&nbsp;graphique&nbsp;de&nbsp;la&nbsp;diapositive&nbsp;8</a></sub></p>

Une fois le moteur documentaire installé et les modèles requis configurés, recherchez dans les pièces du dossier et suivez les références du Wiki jusqu’au texte d’origine.

Si la référence désigne un seul emplacement, ouvrez directement la ligne ou la cellule. Sinon, vérifiez le fichier source. La bibliothèque générale apporte du contexte. Un résumé du Wiki ne constitue pas une preuve indépendante du document qu’il résume. <a href="../../docs/knowledge/background-lookup.md">Vérification des références</a>

<details>
<summary>Comment retrouver une référence du Wiki dans les pièces du dossier</summary>

<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="assets/figures/fr/wiki-dark.svg"><img src="assets/figures/fr/wiki.svg" width="710" alt="Une référence du Wiki ouvre la ligne ou la cellule lorsque son emplacement est unique. À défaut, elle mène au document source."></picture></p>

</details>

## Autres démonstrations

Les démonstrations qui suivent utilisent d’autres relevés fictifs. Leurs comptes et leurs montants sont indépendants de ceux du film.

<details>
<summary>Agent · Vérifier les frais sur le relevé</summary>

<p align="center"><a href="assets/conversation.mp4?raw=1"><img src="assets/north.webp" alt="La fenêtre de FundsTrace en entier. À gauche, une flèche turquoise indique la relation sélectionnée. À droite, la réponse de l’Agent donne la date, le montant et la ligne d’origine des deux virements." width="1200"></a></p>

<p align="center"><sub>Application en chinois · Relevé fictif · Trois échanges scénarisés<br><a href="assets/north.webp?raw=1">Voir en grand</a> &nbsp;·&nbsp; <a href="assets/conversation.mp4?raw=1">Voir les trois échanges · 42 s</a> &nbsp;·&nbsp; <a href="film.fr.md#agent">Lire la description des scènes</a></sub></p>

Additionnez les lignes 8 et 11 du relevé. Les versements de 12 430,86 et de 1 860,79 CNY correspondent aux 14 291,65 CNY de la facture définitive.

<p><a href="samples/北仓运费.csv?raw=1">22 opérations (CSV)</a> &nbsp;·&nbsp; <a href="samples/review.docx?raw=1">Note de contrôle (Word)</a> &nbsp;·&nbsp; <a href="samples/review.canvas?raw=1">Justificatifs (Canvas)</a> &nbsp;·&nbsp; <a href="samples/briefing.pptx?raw=1">Trois diapositives (PPT)</a></p>

Ces exemples sont en chinois. La note, le tableau et les diapositives ont été préparés à partir du même relevé fictif.

</details>

<details>
<summary>Du Wiki au document d’origine</summary>

<p align="center"><a href="assets/library.mp4?raw=1"><img src="assets/library.webp" alt="La note de contrôle du fret d’avril présente deux règlements, l’écart et les fiches associées sur la droite." width="1200"></a></p>

<p align="center"><sub>Le tarif de nuit inclut-il la manutention ? La référence mène au barème d’origine. La visionneuse hors ligne, en lecture seule, présente des fiches rédigées à partir de sept documents fictifs.<br><a href="assets/library.mp4?raw=1">Remonter à la source · 35 s</a> &nbsp;·&nbsp; <a href="assets/library.webp?raw=1">Voir en grand</a> &nbsp;·&nbsp; <a href="assets/library-links.webp?raw=1">Voir le graphe de connaissances</a> &nbsp;·&nbsp; <a href="assets/library-source.webp?raw=1">Voir le barème</a></sub></p>

<details>
<summary>Du départ du 22 avril à la facture définitive</summary>

Le camion est parti de nuit. Le bon de réception a été signé le lendemain. Quelle date détermine le tarif ?

<p align="center"><a href="assets/note-link.webp?raw=1"><img src="assets/note-link.webp" alt="L’éditeur suggère la fiche existante sur les bons signés après minuit." width="1200"></a></p>

<p align="center"><sub>Dans la note de contrôle, tapez <code>[[跨日</code> et choisissez la fiche sur les réceptions après minuit.<br><a href="assets/note-saved.webp?raw=1">Lire la note enregistrée</a></sub></p>

Ici, le contrat retient l’heure de départ. Dans le graphe, la commande « 查关联 » relie la course supplémentaire à la facture définitive en trois étapes.

<p align="center"><a href="assets/citations.mp4?raw=1"><img src="assets/note-path.webp" alt="Trois citations relient le départ, le récapitulatif des deux courses, la note de contrôle et le résumé de la facture définitive." width="1200"></a></p>

<p align="center"><sub>Les flèches vont de la note qui cite à celle qui est citée. Captures de la fenêtre entière, dans l’ordre des opérations. L’outil de test enregistre la note fictive dans un fichier distinct, puis la rouvre pour vérifier les liens.<br><a href="assets/citations.mp4?raw=1">Voir la note et les trois liens · 24 s</a> &nbsp;·&nbsp; <a href="assets/note-path.webp?raw=1">Voir en grand</a> &nbsp;·&nbsp; <a href="film.fr.md#notes">Lire la description des scènes</a></sub></p>

</details>

</details>

<details>
<summary>Quels virements se cachent derrière une liaison ?</summary>

<p align="center"><a href="assets/follow.mp4?raw=1"><img src="assets/trace.webp" alt="Le menu circulaire de la flèche vers le transporteur met en évidence le suivi des sorties." width="1200"></a></p>

<p align="center"><sub>Un clic droit sur un compte affiche ses opérations. Sur une flèche, il permet de suivre les sorties. Pour les 12 430,86 CNY, la destination reste incertaine. Le point jaune ouvre les écritures à vérifier.<br><a href="assets/follow.mp4?raw=1">Suivre un paiement par clic droit · 42 s</a> &nbsp;·&nbsp; <a href="assets/trace.webp?raw=1">Voir en grand</a> &nbsp;·&nbsp; <a href="assets/inquiry.webp?raw=1">Menu du compte</a> &nbsp;·&nbsp; <a href="assets/outbound.webp?raw=1">Écritures à vérifier</a></sub></p>

<details>
<summary>Retrouver la ligne d’origine</summary>

<p align="center"><a href="assets/direction.webp?raw=1"><img src="assets/direction.webp" alt="La fenêtre complète montre le lien sélectionné et les deux virements correspondants dans le volet de droite." width="1200"></a></p>

<p align="center"><sub>Les virements dans le même sens s’affichent un à un à côté du graphe.</sub></p>

<p align="center"><a href="assets/original.webp?raw=1"><img src="assets/original.webp" alt="La fiche d’origine indique le fichier, la feuille, le numéro de ligne et le sens de l’opération dans la fenêtre complète." width="1200"></a></p>

<p align="center"><sub>La ligne 8 de 北仓运费.csv indique 12 430,86 CNY pour les trajets réguliers d’avril, référence DZ-2604-17.</sub></p>

</details>

</details>

<details>
<summary>Qui verse de l’argent sur ce compte et qui en reçoit ?</summary>

Double-cliquez sur un compte pour ne garder que ses liens directs. Choisissez la disposition en couches dans le sens des flux, puis déplacez les comptes par groupes pour espacer les montants et les numéros de compte.

<p align="center"><a href="assets/coast.mp4?raw=1"><img src="assets/coast.webp" alt="Huit comptes. Quatre flèches arrivent sur 岸桥配送 et trois en partent. La flèche turquoise mène à 翰园物流." width="1200"></a></p>

<p align="center"><sub>Un compte parmi 128 comptes fictifs. Les quatre payeurs sont à gauche, les trois bénéficiaires à droite.<br><a href="assets/coast.mp4?raw=1">Voir la manipulation · 27 s</a> &nbsp;·&nbsp; <a href="assets/coast.webp?raw=1">Voir en grand</a> &nbsp;·&nbsp; <a href="assets/shore.webp?raw=1">Voir les 128 comptes</a></sub></p>

</details>

<details>
<summary>Quel compte les deux bénéficiaires ont-ils payé ?</summary>

FT-3917 a payé FT-8046 et FT-9381. Ces deux comptes ont ensuite envoyé de l’argent à FT-8603. On retrouve 3 340,96 CNY à la ligne 16 et 4 240,27 CNY à la ligne 18.

<p align="center"><a href="assets/meeting.mp4?raw=1"><img src="assets/warehouse-centre.webp" alt="Au centre, FT-8603 reçoit de la gauche 3 340,96 et 4 240,27 CNY. Une autre flèche indique des paiements sortants vers la droite." width="1200"></a></p>

<p align="center"><sub>Cinq doubles-clics dans le graphe du transport. On suit deux flèches, puis on remonte les deux autres jusqu’à FT-3917.<br><a href="assets/meeting.mp4?raw=1">Voir les cinq doubles-clics · 26 s</a> &nbsp;·&nbsp; <a href="assets/warehouse-centre.webp?raw=1">Voir en grand</a></sub></p>

<details>
<summary>Vérifier les quatre flèches sur le relevé</summary>

<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="assets/figures/fr/fork-dark.svg"><img src="assets/figures/fr/fork.svg" width="596" alt="Schéma des paiements en CNY. FT-3917 verse 14 291,65 à FT-8046 et 5 100,10 à FT-9381. Ces comptes versent respectivement 3 340,96 et 4 240,27 à FT-8603."></picture></p>

<p align="center"><sub>Quatre relations de paiement du relevé de transport, en CNY. Le cercle doré signale le bénéficiaire commun.</sub></p>

Voir les trois autres comptes &nbsp; <a href="assets/warehouse-origin.webp?raw=1">FT-3917</a> &nbsp;·&nbsp; <a href="assets/warehouse-in.webp?raw=1">FT-8046</a> &nbsp;·&nbsp; <a href="assets/warehouse-out.webp?raw=1">FT-9381</a>

</details>

Un chemin continu ne suffit pas à établir que les mêmes fonds ont circulé d’un compte à l’autre, ni à déterminer la nature des paiements.

Rejouez les opérations dans l’ordre chronologique. La recherche de cycles repère les trajets qui reviennent au compte de départ.

<p align="center"><a href="assets/chronology.webp?raw=1"><picture><source media="(prefers-reduced-motion: no-preference)" srcset="assets/chronology.webp"><img src="assets/dates.webp" alt="Relecture en plein cadre. Les virements s’ajoutent au graphe à mesure que leur heure est atteinte." width="1200"></picture></a></p>

<p align="center"><sub>Rejouez les virements pour repérer les premiers échanges entre comptes.<br><a href="assets/dates.webp?raw=1">Image en taille réelle</a> &nbsp;·&nbsp; <a href="assets/chronology.webp?raw=1">Voir la chronologie · 4,4 s</a></sub></p>

La recherche de chemins et de cycles dépend du périmètre, du nombre de sauts et de la limite de résultats.

</details>

<details>
<summary>Que contient chaque export ?</summary>

- Les graphes PNG, PDF et HTML interactif reproduisent la vue affichée.
- Le fichier Excel contient toutes les opérations suivies sur ce canevas, même celles qui correspondent à des liens masqués.
- Le rapport HTML du dossier entier relance le calcul avec les paramètres de la dernière analyse réussie.

<p align="center"><a href="assets/scope.mp4?raw=1"><img src="assets/scope.webp" alt="L’export PNG reprend la vue filtrée avec 11 comptes sur 16 et 11 relations sur 17." width="1200"></a></p>

<p align="center"><sub>En limitant la vue au 9 mai inclus, on voit 15 opérations. L’export Excel conserve les 22 opérations suivies sur ce canevas.<br><a href="assets/scope.mp4?raw=1">Comparer les périmètres d’export · 25 s</a> &nbsp;·&nbsp; <a href="assets/scope.webp?raw=1">Voir en grand</a> &nbsp;·&nbsp; <a href="assets/interval.webp?raw=1">Période choisie</a> &nbsp;·&nbsp; <a href="assets/workbook.webp?raw=1">Périmètre Excel</a></sub></p>

Avant de partager un export, vérifiez les champs sensibles et les opérations liées aux connexions masquées. <a href="../../docs/workspace-guide.md">Guide de l’espace de travail</a>

</details>

Chaque canevas garde ses propres groupes de comptes, ses notes et sa disposition. <a href="../../docs/workspace-guide.md">Guide de l’espace de travail</a>

Les captures montrent l’interface chinoise exécutée à partir du code source de FundsTrace 0.2.1 avec des données fictives. GitHub Releases indique la version de l’installateur. <a href="film.fr.md">Toutes les vidéos et leurs descriptions</a>

## Utiliser FundsTrace sous Windows

<p><a href="https://fundstrace.cn/download.html">Téléchargement pour Windows</a> &nbsp;·&nbsp; <a href="https://github.com/Eysn0130/FundsTrace/releases/latest">Dernière version publiée</a> &nbsp;·&nbsp; <a href="https://fundstrace.cn/download.html#hardware">Configuration requise</a> &nbsp;·&nbsp; <a href="../../docs/desktop-delivery.md">Installation et mise à niveau</a></p>

Vérifiez sur le site officiel la configuration requise pour Windows x64, puis choisissez le programme d’installation sur GitHub Releases. Si le programme d’installation n’est pas signé, vérifiez sa provenance et sa somme de contrôle avant de l’exécuter.

Avant toute mise à niveau, quittez l’application et sauvegardez le répertoire de données ainsi que les originaux. La version 0.2.1 utilise un répertoire distinct, <code>data-v2</code>. Les dossiers de l’ancien répertoire <code>data</code> ne migrent pas automatiquement.

Les dossiers restent sur votre ordinateur. Une archive <code>.fundcase</code> ne contient pas les fichiers d’origine importés. Sauvegardez-les séparément. L’importation et le suivi fonctionnent sans modèle. Pour l’inférence locale, téléchargez les modèles séparément ou importez-les hors ligne. <a href="https://fundstrace.cn/docs.html#data">Données et sauvegardes</a>

## Un virement présent sur deux relevés

Réunissez les relevés de banques et de prestataires de paiement au format Excel, CSV ou PDF pris en charge. Vérifiez colonne par colonne la date et l’heure, le compte, le montant et le sens de l’opération.

Après confirmation que le débit et le crédit correspondent au même virement, FundsTrace le compte une seule fois et conserve les deux écritures d’origine. Les écritures non rapprochées restent distinctes. Les totaux sont calculés séparément pour chaque devise.

<p><a href="../../docs/import-lifecycle.md">Importation et reprise</a> &nbsp;·&nbsp; <a href="../../docs/money-contract.md">Montants et devises</a></p>

Le site propose un autre relevé pour s’exercer, avec 12 opérations fictives. Ouvrez une flèche qui regroupe plusieurs virements et vérifiez chacun à la ligne d’origine.

<p><a href="https://fundstrace.cn/docs.html#examples">Suivre l’exercice</a> &nbsp;·&nbsp; <a href="https://fundstrace.cn/assets/fundstrace-synthetic.csv">Télécharger le relevé fictif en CSV</a></p>

<details>
<summary>Comment vérifier votre résultat ?</summary>

N’importez qu’un seul des deux fichiers. Le graphe complet compte 7 comptes et 8 relations orientées. Sur la flèche de SYN-C001 à SYN-F001, les lignes 6 et 10 totalisent 162 500,50 CNY. Tous émetteurs confondus, SYN-F001 a reçu quatre virements pour un total de 437 501,00 CNY.

<p><a href="../../docs/examples/harbor-path/fundstrace-synthetic.xlsx?raw=1">Même relevé au format XLSX</a> &nbsp;·&nbsp; <a href="../../docs/examples/harbor-path/README.md">Tutoriel et exemples d’export</a></p>

</details>

## Quand faut-il un nouvel examen en mode 2+1 ?

Des règles servent d’abord à identifier les colonnes, à rapprocher deux écritures et à déterminer la destination des fonds.

Quand le mode 2+1 est activé, deux modèles locaux examinent séparément les points admissibles qui restent à trancher sur pièces. En cas de désaccord ou de confiance insuffisante, DeepSeek Harness peut coordonner un nouvel examen.

<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="assets/figures/fr/review-dark.svg"><img src="assets/figures/fr/review.svg" width="680" alt="Deux avis indépendants, suivis si nécessaire d’un nouvel examen. L’original doit être vérifié avant toute validation."></picture></p>

Le logiciel doit relire et vérifier l’original avant de retenir un résultat. Les points non résolus restent à examiner par une personne.

Le mode 2+1 dépend de la version Windows, des modèles locaux et de la configuration. Dans les sources de la version 0.2.1 pour Windows, le réexamen en environnement isolé est désactivé par défaut. <a href="../../docs/decision-acceptance.md">Conditions de réexamen</a>

## Fonctionnement sur votre ordinateur

<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="assets/figures/fr/layers-dark.svg"><img src="assets/figures/fr/layers.svg" width="760" alt="Electron gère le bureau et le service local. L’interface appelle le service Python via FastAPI. Les données sont conservées dans DuckDB, à part des originaux."></picture></p>

<p align="center"><sub>Architecture du bureau et des données locales</sub></p>

- <a href="https://www.electronjs.org/">Electron</a> gère les fenêtres et le service Python local. <a href="https://g6.antv.antgroup.com/">G6</a> dessine les relations entre comptes. Les volets des dossiers et des imports utilisent <a href="https://react.dev/">React</a>.
- <a href="https://fastapi.tiangolo.com/">FastAPI</a> fournit l’API des dossiers. <a href="https://duckdb.org/">DuckDB</a> conserve leurs données. Des modules en <a href="https://rust-lang.org/">Rust</a> traitent certaines cellules XLSX et encodent ou décodent les données temporaires d’importation.
- <a href="https://github.com/ggml-org/llama.cpp">llama.cpp</a> exécute les modèles en local. La base documentaire utilise <a href="https://github.com/Tencent/WeKnora">WeKnora</a> Lite.
- L’Agent utilise <a href="https://github.com/deepseek-ai/deepseek-harness">DeepSeek Harness</a> (DSH). L’extension du canevas propose des procédures de vérification via les Skills et des outils de consultation du dossier en lecture seule via MCP.

<p><a href="../../docs/evolution.md">Architecture et évolution</a> &nbsp;·&nbsp; <a href="../../docs/api-contract.md">Contrat de l’API</a> &nbsp;·&nbsp; <a href="../../THIRD_PARTY_NOTICES.md">Mentions relatives aux tiers</a></p>

<details>
<summary>Sources et documentation</summary>

<p><a href="../../design-qa.md">Vérification de l’interface</a> &nbsp;·&nbsp; <a href="../../docs/performance.md">Mesure des performances</a> &nbsp;·&nbsp; <a href="../../docs/brand/README.md">Éléments de marque</a> &nbsp;·&nbsp; <a href="../../docs/source-boundaries.md">Périmètre des sources et des données</a> &nbsp;·&nbsp; <a href="../../CONTRIBUTING.md">Guide de contribution</a></p>

**Essai local avec des données fictives**

Dans un terminal POSIX à la racine du dépôt, utilisez Python 3.11, Node 22.22.1 et uv. Ouvrez l’adresse locale affichée. Ctrl+C arrête le programme et supprime les données temporaires.

~~~sh
uv venv --python 3.11
uv pip sync requirements-dev.lock
npm --prefix frontend ci
npm --prefix frontend run build
.venv/bin/python scripts/preview_synthetic.py
~~~

</details>

## Contribuer

Une colonne mal reconnue ? Un passage du guide difficile à comprendre ? Vos retours nous aident dans les deux cas.

- <a href="https://github.com/Eysn0130/FundsTrace/issues">Signaler un problème</a> · Indiquez le système, la version de l’application, les étapes à suivre, le résultat attendu et le résultat obtenu. Joignez uniquement le minimum de données fictives nécessaire. Excluez toute transaction réelle, tout original, tout secret et tout répertoire local de données.
- <a href="../../CONTRIBUTING.md">Guide de contribution</a> · Lisez au préalable le guide de contribution et les règles relatives aux sources et aux données. Limitez chaque modification à un problème et joignez les tests ainsi que leurs résultats. Les droits accordés pour toute contribution externe doivent être confirmés séparément. <a href="../../docs/source-boundaries.md">Périmètre des sources et des données</a>

Merci à toutes les personnes qui reproduisent les anomalies, vérifient les formats de relevés, améliorent le code ou précisent la documentation.

<a href="https://github.com/Eysn0130/FundsTrace/graphs/contributors">Contributeurs sur GitHub</a> &nbsp; <a href="#star-history"><picture><source media="(prefers-color-scheme: dark)" srcset="assets/star-link-dark.svg"><img src="assets/star-link.svg" width="173" alt="Voir l’historique des étoiles"></picture></a>

## Licence

Le code source de FundsTrace est consultable selon la licence « 循迹 FundsTrace 社区使用与源码许可协议 1.0 ». Le texte chinois fait foi. L’étude personnelle, la recherche et l’analyse personnelle non commerciale sont gratuites. Selon les conditions générales, les essais et l’utilisation par une organisation, les usages commerciaux et les services en ligne destinés à des tiers exigent une autorisation écrite préalable.

La diffusion d’une version modifiée impose de conserver les mentions et de publier le code source complet correspondant. Les licences MIT antérieures, les droits des tiers et les autorisations spéciales restent en vigueur.

<p><a href="../../LICENSE">Texte chinois et traduction anglaise indicative</a> &nbsp;·&nbsp; <a href="../../docs/licensing.en.md">Conditions et contact pour les licences</a> &nbsp;·&nbsp; <a href="../../THIRD_PARTY_NOTICES.md">Mentions relatives aux tiers</a> &nbsp;·&nbsp; <a href="share.md#fr">Partager FundsTrace</a></p>

## Star History

<p align="center"><a href="https://www.star-history.com/#Eysn0130/FundsTrace&amp;Date"><picture><source media="(prefers-color-scheme: dark)" srcset="assets/stars-dark.svg"><img src="assets/stars.svg" width="580" alt="Étoiles sur GitHub en 2026. Trois le 1er novembre, six le 1er décembre et sept le 29 décembre."></picture></a></p>

<p align="center"><sub>Trois relevés publics du nombre d’étoiles. La ligne relie uniquement les observations. <a href="https://www.star-history.com/#Eysn0130/FundsTrace&amp;Date">Voir sur Star History</a></sub></p>
