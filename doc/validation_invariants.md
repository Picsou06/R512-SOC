# Validation : invariants (V.3)

Résultats de la mesure des invariants sur des simulations complètes, à reprendre dans la
partie « Validation » du rapport. Mesures faites le 1er décembre 2026, configuration de
référence (`configs/reference.json`), graines 1, 2 et 3, après le retrait du sens unique
de l'allée `TOILET_PAPER` (remplacé par un abandon à 2 m si le rayon est déjà vide) et
l'ajout de l'évitement différencié par profil et de la recherche d'un autre produit en cas
de blocage (5.1 et 5.3, voir [`contact_model.md`](contact_model.md) pour l'historique de
ces deux évolutions).

Rappel du cahier des charges : *clients présents + clients sortis = clients au départ,
stock restant + objets pris = stock de départ, chevauchement maximal entre deux clients,
nombre de clients dans un rayon ou hors du magasin (doit valoir 0).*

## Commande

```powershell
.venv\Scripts\python check_invariants.py configs/reference.json --seeds 3
```

Le script contrôle les invariants à la fin de chaque pas de temps (0,1 s), après la
correction des positions entre clients :

- **conservation des clients** : clients en attente d'entrer + clients entrés (présents
  ou sortis) = clients prévus par la configuration.
- **conservation du stock** : stock restant + objets dans les paniers = stock de départ,
  et stock jamais négatif.
- **caisses** : chaque client en route vers une caisse, en file ou en train de payer est
  dans la file d'une seule caisse, celle qu'il a choisie. Une caisse sert au plus un
  client, le premier de sa file.
- **fin de simulation** : tous les clients sont sortis, chaque client qui a un produit a
  payé une seule fois, et aucun client sans produit n'a payé.
- **chevauchement entre clients** : plus grande interpénétration entre deux clients
  (somme des rayons moins la distance entre centres).
- **clients dans un rayon** : plus grande pénétration d'un client dans un obstacle (rayon,
  mur ou caisse), mesurée par rapport aux **rectangles exacts** de la configuration, et
  non par rapport aux boules qui les approchent dans le modèle.
- **clients hors du magasin** : plus grand dépassement des bords du magasin.

Les trois dernières mesures sont des écarts : on relève leur maximum et le nombre de
pas où elles dépassent 1 cm.

## Résultats

200 clients par simulation, stocks de départ : `TOILET_PAPER` 50, `POKEMON` 47,
`AIR_CONDITIONER` 23.

| Invariant                                   | Graine 1          | Graine 2          | Graine 3          | Attendu |
| ------------------------------------------- | ----------------- | ----------------- | ----------------- | ------- |
| Clients sortis / clients au départ          | 200 / 200         | 200 / 200         | 200 / 200         | Tous    |
| Durée de la simulation                      | 340,0 s           | 333,7 s           | 341,0 s           |         |
| Erreurs de conservation des clients         | 0                 | 0                 | 0                 | 0       |
| Erreurs de conservation du stock            | 0                 | 0                 | 0                 | 0       |
| Stock final                                 | 0 / 0 / 0         | 0 / 0 / 0         | 0 / 0 / 0         | ≥ 0     |
| Erreurs sur les caisses                     | 0                 | 0                 | 0                 | 0       |
| Clients qui ont payé                        | 70                | 76                | 71                |         |
| Chevauchement maximal après correction      | 1,41 cm (233,7 s) | 0,59 cm (310,2 s) | 1,12 cm (137,4 s) | ≈ 0     |
| Paires × pas au-dessus de 1 cm              | 2                 | 0                 | 2                 | 0       |
| Pénétration maximale dans un obstacle       | 0                 | 0                 | 0                 | 0       |
| Dépassement maximal des bords du magasin    | 0                 | 0                 | 0                 | 0       |

## Écarts relevés

- **Chevauchement entre clients** : ce n'est pas tout à fait zéro. La correction des
  positions (`StoreModel._separate_clients`) écarte les paires qui se chevauchent par
  balayages successifs, avec au plus 20 balayages (`MAX_SEPARATION_SWEEPS`). Dans les
  zones les plus denses (devant `TOILET_PAPER` et dans les files de caisse), écarter une
  paire peut en recréer une autre. Le dernier balayage laisse alors un petit reste, sur 0 à
  2 pas sur plus de 3 300 selon la graine, comparable à ce qui était mesuré avant 5.1
  (sous 2 cm). Une première version de 5.1 faisait aussi dépendre de la prudence le rayon
  de détection de l'évitement anticipé (pas seulement sa force), ce qui portait ce reste
  jusqu'à 12 cm : un rayon de détection plus grand dilue la force de réaction à courte
  distance (elle est proportionnelle à l'écart entre la distance et le rayon, donc plus
  faible à distance égale si le rayon est plus grand), si bien qu'un client prudent
  réagissait de plus loin mais moins franchement à l'approche, pour un résultat plus
  mauvais qu'uniforme. Vérifié par comparaison contrôlée (rayon fixe contre rayon mis à
  l'échelle par la prudence, mêmes graines) : seule la force de réaction est maintenant
  mise à l'échelle par la prudence, pas le rayon de détection (voir
  [`contact_model.md`](contact_model.md)).
- **Obstacles et bords** : aucune pénétration, même mesurée par rapport aux rectangles
  exacts. La projection `Obstacles.push_out` replace chaque client hors des boules qui
  recouvrent les obstacles, et ces boules débordent légèrement des rectangles : le client
  reste donc toujours un peu à l'extérieur du vrai rectangle.
- **Stock** : les trois produits sont épuisés à chaque simulation, et 280 produits ont
  manqué (voir [`resultats_m3.md`](resultats_m3.md) pour le choix de ces stocks). C'est
  voulu : le scénario de référence est une pénurie, avec une demande bien plus grande que
  le stock. L'invariant (stock restant + objets pris = stock de départ) reste exact à
  chaque pas.

Le chevauchement avant correction (jusqu'à 30 cm, voir [`indicateurs.md`](indicateurs.md))
n'est pas un invariant : c'est l'intensité du contact que le client « voulait » avant que
la correction ne l'en empêche.

## Invariants qui ne s'appliquent pas

La quantité de mouvement et l'énergie ne sont pas conservées : chaque client avance par
lui-même vers son objectif (il accélère, freine et s'arrête), et la correction des
positions est une projection géométrique, pas une collision élastique. Il n'y a donc pas
de grandeur physique conservée à mesurer, et le rapport devra le dire (voir V.6).

## Conclusion

Les invariants de conservation (clients, stock) et les règles des caisses sont respectés
exactement sur les trois graines. Les contraintes géométriques sont respectées à 1,4 cm
près entre clients, sur de rares pas isolés, et exactement pour les obstacles et les
bords. Si l'on veut supprimer le reste de chevauchement, il suffit d'augmenter
`MAX_SEPARATION_SWEEPS`, mais cela augmente le temps de calcul dans les zones denses.
