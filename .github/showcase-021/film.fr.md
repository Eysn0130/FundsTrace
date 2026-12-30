<a name="fr"></a>
<p align="center"><a name="zh-cn" href="film.md">🇨🇳&#160;简&#8288;体&#8288;中&#8288;文</a> &thinsp; <a name="en" href="film.en.md">🇺🇸&#160;English</a> &thinsp; <a name="ja" href="film.ja.md">🇯🇵&#160;日&#8288;本&#8288;語</a> &thinsp; <strong>🇫🇷&#160;Français</strong> &thinsp; <a name="ru" href="film.ru.md">🇷🇺&#160;Русский</a> &thinsp; <a name="pt-br" href="film.pt-BR.md">🇧🇷&#160;Português</a> &thinsp; <a name="ko" href="film.ko.md">🇰🇷&#160;한&#8288;국&#8288;어</a> &thinsp; <a name="zh-tw" href="film.zh-TW.md">🇹🇼&#160;繁&#8288;體&#8288;中&#8288;文</a></p>

# Films et démonstrations de FundsTrace

[Retour à FundsTrace](README.fr.md) · [Guide d’utilisation](https://fundstrace.cn/docs.html)

[Film de présentation](#film) · [Paiements](#analysis) · [Frais](#agent) · [Bibliothèque](#library) · [Notes](#notes) · [Suivi](#trace) · [Graphe](#coast) · [Bénéficiaire](#meeting) · [Export](#export) · [Chronologie](#time)

Toutes les vidéos sont sans son. Les démonstrations utilisent des données fictives. Certaines séquences ont été montées ou leur vitesse modifiée. Les captures montrent l’interface chinoise exécutée à partir du code source de FundsTrace 0.2.1 avec des données fictives. GitHub Releases indique la version de l’installateur.

<a name="film"></a>

## Où va l’argent ?

[Voir « Où va l’argent ? » · 33 s](assets/panorama.mp4?raw=1) · [Image fixe en taille réelle](assets/panorama.webp?raw=1) · [Description des images (VTT)](site/tracks/fr/panorama.vtt?raw=1)

Choisissez un virement dans un réseau de 1 024 comptes. Passez du côté du bénéficiaire pour voir ce qui s’est passé avant et après l’encaissement.

Film muet mêlant animation 3D et prises de vue de l’interface en chinois. Les opérations sont fictives, le dialogue avec l’Agent est scénarisé et les quatre fichiers ont été préparés à l’avance.

<p align="center"><a href="assets/panorama.mp4?raw=1"><img src="assets/panorama.webp" alt="Affiche du film. Des rubans de transactions entourent la fenêtre de FundsTrace, avec le graphe à gauche et les montants indiqués par l’Agent à droite." width="1200"></a></p>

- `00:00` Un trait doré signale un virement de 361 279,92 CNY. La caméra recule, dévoilant les 1 202 opérations fictives, puis les 1 024 comptes sur le graphe de FundsTrace.
- `00:04` Cinq comptes à gauche versent de l’argent à Tingxiu (亭岫联运), qui paie cinq comptes à droite. Dans le volet Agent, la question porte sur les principaux bénéficiaires.
- `00:08` La réponse préparée liste les cinq bénéficiaires. Les trois premiers ont reçu 1 099 814,29 CNY, soit 77,16 % des versements de Tingxiu.
- `00:12` Le rapport sur les flux financiers s’ouvre dans l’espace de travail. La conversation reste visible à droite.
- `00:15` Sur la diapositive 4, la largeur des bandes indique les montants. Le classeur Excel détaille les entrées et sorties des mêmes comptes.
- `00:18` Le tableau sépare les deux groupes de paiements. Une note du Wiki hors ligne prend pour repère l’heure à laquelle Shuangting (霜亭仓储) a reçu 361 279,92 CNY.
- `00:21` Dans le graphe des connaissances, on part des opérations de Tingxiu. Deux notes, sur la chronologie de Shuangting et le huitième paiement, mènent à la courbe des paiements cumulés du diaporama.
- `00:24` Retour au graphe des comptes. Le paiement du 17 avril, ligne 432, précède l’encaissement de la ligne 443. La sélection manuelle comprend cet encaissement et les 11 paiements suivants.
- `00:27` Les liens vers les trois premiers bénéficiaires s’allument tour à tour. À eux trois, ils ont reçu 58,65 % des versements ultérieurs. La chronologie seule ne suffit pas à établir l’origine des fonds.
- `00:31` La lumière passe sur l’icône et le nom 循迹 FundsTrace.

<a name="analysis"></a>

## Interroger l’Agent sans quitter le graphe

[Trois questions à l’Agent · 54 s](assets/analysis.mp4?raw=1) · [Image fixe en taille réelle](assets/payments.webp?raw=1) · [Description des images (VTT)](site/tracks/fr/analysis.vtt?raw=1)

Passez du payeur au bénéficiaire et regroupez les 11 paiements suivants par compte. Le dialogue est scénarisé et le changement de vue est manuel. La durée de la vidéo ne mesure pas la vitesse du modèle.

- `00:00` La fenêtre apparaît en entier. À gauche, une flèche turquoise relie Tingxiu (亭岫联运) à Shuangting (霜亭仓储). La première question s’inscrit à droite. Les échanges ont été écrits à l’avance.
- `00:04` Tingxiu a versé de l’argent à cinq comptes sur la période. La première question demande à l’Agent de classer les bénéficiaires par montant reçu.
- `00:07` Yingquan, Shuangting, Hanhe, Tanhe et Shuotang apparaissent ligne par ligne. Les trois premiers totalisent 1 099 814,29 CNY.
- `00:11` Du 7 au 28 avril, Tingxiu a versé 1 425 369,34 CNY. La part des trois premiers bénéficiaires atteint 77,16 %.
- `00:16` La deuxième question porte sur Shuangting. Tous ses paiements ont-ils eu lieu après réception du virement de Tingxiu ?
- `00:20` Le 17 avril, Shuangting a payé 50 918,16 CNY à Qinlu. Elle n’a reçu les 361 279,92 CNY que le lendemain. Ces opérations figurent aux lignes 432 et 443.
- `00:24` Après l’encaissement du 18 avril à 08:26:36, les 11 paiements totalisent 522 597,86 CNY. Le paiement de la veille est exclu.
- `00:28` La troisième question demande de regrouper les 11 paiements par compte bénéficiaire et de citer les trois montants cumulés les plus élevés avec les lignes correspondantes.
- `00:33` Sur neuf bénéficiaires, Zhetai, Zhaodao et Shawan ont reçu à eux trois 306 487,27 CNY, soit 58,65 % des 11 paiements ultérieurs.
- `00:37` Zhetai a reçu 57 870,23 CNY et 52 988,33 CNY, soit 110 858,56 CNY au total. Ces montants figurent aux lignes 469 et 697.
- `00:40` L’en-tête de S-1024.csv compte pour la première ligne. Il faut d’autres justificatifs pour savoir si les fonds de Tingxiu ont servi aux paiements ultérieurs.
- `00:46` Le graphe affiche les opérations sélectionnées à la main. Les traits turquoise désignent tour à tour Zhetai, Zhaodao et Shawan. Les deux derniers paiements figurent aux lignes 510 et 536.
- `00:51` Les trois comptes sont sélectionnés à la fois. À droite, les montants et les numéros de ligne permettent de vérifier les opérations dans le fichier source.

Les démonstrations qui suivent utilisent d’autres relevés fictifs. Leurs comptes et leurs montants sont indépendants de ceux du film.

<a name="agent"></a>

## Agent · Vérifier les frais sur le relevé

[Voir les trois échanges · 42 s](assets/conversation.mp4?raw=1) · [Image en taille réelle](assets/north.webp?raw=1) · [Description des images (VTT)](site/tracks/fr/conversation.vtt?raw=1)

Séquence enregistrée dans l’application en chinois avec des données fictives. Les trois échanges écrits à l’avance s’affichent progressivement. Les durées ne mesurent pas la vitesse du modèle.

- `00:00` À gauche, le graphe des virements. À droite, la relecture de trois échanges rédigés à l’avance.
- `00:04` La première réponse relève deux règlements de transport pour un total de 14 291,65 CNY.
- `00:09` La ligne 8 indique 12 430,86 CNY et la ligne 11, 1 860,79 CNY.
- `00:14` Le projet de facture s’élève à 14 611,65 CNY, soit 320 CNY de plus que la somme payée.
- `00:19` L’écart correspond à deux frais de manutention. Il reste à vérifier les départs et la facture finale.
- `00:26` Les bons de transport confirment deux départs après 22 h, les 22 et 27 avril.
- `00:31` Le tarif de nuit inclut la manutention pour les deux trajets. La facture finale déduit 320 CNY.
- `00:36` La note de contrôle énumère les justificatifs. Seuls ces deux paiements ont été vérifiés, sans les autres mois ni les remboursements.

<a name="library"></a>

## Du Wiki au document d’origine

[Remonter à la source · 35 s](assets/library.mp4?raw=1) · [Image en taille réelle](assets/library.webp?raw=1) · [Description des images (VTT)](site/tracks/fr/library.vtt?raw=1)

Le tarif de nuit inclut-il la manutention ? La référence mène au barème d’origine. La visionneuse hors ligne, en lecture seule, présente des fiches rédigées à partir de sept documents fictifs.

- `00:00` Le lecteur hors ligne ouvre la note de contrôle d’avril. Elle cite sept documents fictifs.
- `00:07` Le graphe des connaissances montre les entrées directement liées à la note.
- `00:11` De retour dans la note, un lien ouvre les conditions tarifaires du transport.
- `00:16` La sélection de la clause sur le tarif de nuit et la manutention affiche un extrait à droite.
- `00:23` On passe de l’extrait à la page d’origine, puis on agrandit la clause.
- `00:28` Entre 22 h et 5 h le lendemain, les 745 CNY par trajet comprennent la manutention.

<a name="notes"></a>

## Du départ du 22 avril à la facture définitive

[Voir la note et les trois liens · 24 s](assets/citations.mp4?raw=1) · [Image en taille réelle](assets/note-path.webp?raw=1) · [Description des images (VTT)](site/tracks/fr/citations.vtt?raw=1)

Captures de la fenêtre entière, dans l’ordre des opérations. L’outil de test enregistre la note fictive dans un fichier distinct, puis la rouvre pour vérifier les liens.

- `00:00` La livraison a été signée après minuit. Le tarif de quel jour s’applique ? Ouvrez la note de contrôle des frais de transport d’avril.
- `00:03` Dans la rubrique sur les livraisons à cheval sur deux jours, précisez que, pour ce trajet, le tarif de nuit dépend de l’heure de départ.
- `00:06` Saisissez « [[跨日 » et choisissez la note proposée sur le contrôle des réceptions du lendemain.
- `00:09` Vérifiez l’aperçu. L’outil de test enregistre la note dans un fichier distinct, puis la relit. Le lien figure toujours à la fin.
- `00:12` Dans le graphe de connaissances, cherchez le lien entre le bon du 22 avril et le résumé de la facture définitive.
- `00:16` Trois références les relient en passant par la synthèse des deux trajets et la note de contrôle d’avril.
- `00:20` Revenez au bon. Départ le 22 avril à 22 h 18, réception le 23 à 0 h 26. Les 745 CNY de transport et les 184,65 CNY de péage font 929,65 CNY.

<a name="trace"></a>

## Quels virements se cachent derrière une liaison ?

[Suivre un paiement par clic droit · 42 s](assets/follow.mp4?raw=1) · [Image en taille réelle](assets/trace.webp?raw=1) · [Description des images (VTT)](site/tracks/fr/follow.vtt?raw=1)

- `00:00` Un clic droit sur le compte destinataire permet d’ouvrir ses opérations.
- `00:05` Le compte FT-8046 affiche deux crédits et trois débits.
- `00:11` Fermez le volet de gauche. Sur la flèche, faites un clic droit et choisissez 去向 pour suivre les sorties.
- `00:16` La flèche regroupe deux paiements. Cochez celui de 12 430,86 CNY du 7 mai.
- `00:22` Prenez ce virement comme point de départ et revenez au graphe.
- `00:27` La destination reste incertaine. Le point jaune révèle deux éléments à vérifier.
- `00:32` Ouvrez le panneau de vérification du parcours, puis le détail de l’opération d’origine.
- `00:38` Le montant de la ligne 8 de 北仓运费.csv correspond au montant de départ.

<a name="coast"></a>

## Qui verse de l’argent sur ce compte et qui en reçoit ?

[Voir la manipulation · 27 s](assets/coast.mp4?raw=1) · [Image en taille réelle](assets/coast.webp?raw=1) · [Description des images (VTT)](site/tracks/fr/coast.vtt?raw=1)

- `00:00` Le graphe représente 128 comptes fictifs et 134 liens orientés.
- `00:05` Zoomez sur 岸桥配送. Un double clic isole les comptes en relation directe avec lui.
- `00:10` Il reste huit comptes et sept liens. Passez à la disposition par niveaux de flux.
- `00:14` Ce compte reçoit des paiements de quatre comptes et en règle trois autres.
- `00:19` Maintenez Ctrl pendant la sélection, puis déplacez les comptes ensemble.
- `00:23` La flèche cyan indique un versement de 78 473,64 CNY à 翰园物流.

<a name="meeting"></a>

## Quel compte les deux bénéficiaires ont-ils payé ?

[Voir les cinq doubles-clics · 26 s](assets/meeting.mp4?raw=1) · [Image en taille réelle](assets/warehouse-centre.webp?raw=1) · [Description des images (VTT)](site/tracks/fr/meeting.vtt?raw=1)

- `00:00` Le graphe du transport contient 16 comptes fictifs et 17 relations orientées. Double-cliquez sur FT-3917.
- `00:03` Il reste ce compte et ses cinq voisins directs. FT-3917 a versé 14 291,65 CNY à FT-8046 et 5 100,10 CNY à FT-9381. Double-cliquez sur FT-8046.
- `00:08` Quatre comptes s’affichent autour de FT-8046, lui compris. La ligne 16 indique un versement de 3 340,96 CNY à FT-8603 le 9 mai. Double-cliquez sur FT-8603.
- `00:12` Deux flèches arrivent à gauche de FT-8603. L’autre versement vient de FT-9381. La ligne 18 indique 4 240,27 CNY le 11 mai. Remontez cette flèche.
- `00:17` Double-cliquez sur FT-9381. Il reste cinq comptes. En haut à gauche, FT-3917 a aussi payé ce compte. Double-cliquez à nouveau sur FT-3917.
- `00:23` Les six comptes de départ réapparaissent. Les deux bénéficiaires ont payé FT-8603, mais on ne peut pas en déduire qu’ils lui ont reversé les fonds reçus de FT-3917.

<a name="export"></a>

## Que contient chaque export ?

[Comparer les périmètres d’export · 25 s](assets/scope.mp4?raw=1) · [Image en taille réelle](assets/scope.webp?raw=1) · [Description des images (VTT)](site/tracks/fr/scope.vtt?raw=1)

- `00:00` Fixez la fin de la période au 9 mai à 23:59:59.
- `00:05` Il reste 11 comptes, 11 liens et 15 opérations à l’écran.
- `00:10` Ouvrez l’export. Le PNG ne reprend que la partie visible du graphe.
- `00:15` Le HTML interactif et le PDF reprennent eux aussi la vue actuelle.
- `00:20` Avec Excel, les 22 opérations suivies sur ce canevas sont incluses.

<a name="time"></a>

## Chronologie

[Voir la chronologie · 4,4 s](assets/chronology.webp?raw=1) · [Image en taille réelle](assets/dates.webp?raw=1)

- `00:00` Les 22 opérations défilent par ordre chronologique. Chaque virement apparaît à l’heure où il a eu lieu.

[Retour à FundsTrace](README.fr.md) · [Site officiel](https://fundstrace.cn/)
