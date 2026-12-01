# Validation : invariants (V.3)

Résultats de la mesure des invariants sur des simulations complètes, à reprendre dans la
partie « Validation » du rapport. Mesures faites le 1er décembre 2026 sur le commit
`faf7b75` (avec les profils de client et l'évitement anticipé de M5), configuration de
référence (`configs/reference.json`), graines 1, 2 et 3.

Rappel du cahier des charges : *clients présents + clients sortis = clients au départ ;
stock restant + objets pris = stock de départ ; chevauchement maximal entre deux clients ;
nombre de clients dans un rayon ou hors du magasin (doit valoir 0).*

## Commande

```powershell
.venv\Scripts\python check_invariants.py configs/reference.json --seeds 3
```

Le script contrôle les invariants à la fin de chaque pas de temps (0,1 s), après la
correction des positions entre clients :

- **conservation des clients** : clients en attente d'entrer + clients entrés (présents
  ou sortis) = clients prévus par la configuration ;
- **conservation du stock** : stock restant + objets dans les paniers = stock de départ,
  et stock jamais négatif ;
- **caisses** : chaque client en route vers une caisse, en file ou en train de payer est
  dans la file d'une seule caisse, celle qu'il a choisie ; une caisse sert au plus un
  client, le premier de sa file ;
- **fin de simulation** : tous les clients sont sortis, chaque client qui a un produit a
  payé une seule fois, et aucun client sans produit n'a payé ;
- **chevauchement entre clients** : plus grande interpénétration entre deux clients
  (somme des rayons moins la distance entre centres) ;
- **clients dans un rayon** : plus grande pénétration d'un client dans un obstacle (rayon,
  mur ou caisse), mesurée par rapport aux **rectangles exacts** de la configuration, et
  non par rapport aux boules qui les approchent dans le modèle ;
- **clients hors du magasin** : plus grand dépassement des bords du magasin.

Les trois dernières mesures sont des écarts : on relève leur maximum et le nombre de
pas où elles dépassent 1 cm.

## Résultats

300 clients par simulation, stocks de départ : `TOILET_PAPER` 50, `POKEMON` 47,
`AIR_CONDITIONER` 23.

| Invariant                                   | Graine 1          | Graine 2          | Graine 3          | Attendu |
| ------------------------------------------- | ----------------- | ----------------- | ----------------- | ------- |
| Clients sortis / clients au départ          | 300 / 300         | 300 / 300         | 300 / 300         | Tous    |
| Durée de la simulation                      | 501,1 s           | 501,4 s           | 503,3 s           |         |
| Erreurs de conservation des clients         | 0                 | 0                 | 0                 | 0       |
| Erreurs de conservation du stock            | 0                 | 0                 | 0                 | 0       |
| Stock final                                 | 0 / 0 / 0         | 0 / 0 / 0         | 0 / 0 / 0         | ≥ 0     |
| Erreurs sur les caisses                     | 0                 | 0                 | 0                 | 0       |
| Clients qui ont payé                        | 70                | 71                | 74                |         |
| Chevauchement maximal après correction      | 0,58 cm (260,8 s) | 1,69 cm (237,6 s) | 0,10 cm (273,5 s) | ≈ 0     |
| Paires × pas au-dessus de 1 cm              | 0                 | 2                 | 0                 | 0       |
| Pénétration maximale dans un obstacle       | 0                 | 0                 | 0                 | 0       |
| Dépassement maximal des bords du magasin    | 0                 | 0                 | 0                 | 0       |

## Écarts relevés

- **Chevauchement entre clients** : ce n'est pas tout à fait zéro. La correction des
  positions (`StoreModel._separate_clients`) écarte les paires qui se chevauchent par
  balayages successifs, avec au plus 20 balayages (`MAX_SEPARATION_SWEEPS`). Dans les
  zones les plus denses (devant `TOILET_PAPER` et dans les files de caisse, vers 240 à
  270 s), écarter une paire peut en recréer une autre. Le dernier balayage laisse alors un
  petit reste : au pire 1,69 cm, sur 2 pas seulement en 5 000, soit moins de 4 % du rayon
  (0,25 m pour un client « normal »). L'écart ne s'accumule pas : il est corrigé au pas
  suivant.
- **Obstacles et bords** : aucune pénétration, même mesurée par rapport aux rectangles
  exacts. La projection `Obstacles.push_out` replace chaque client hors des boules qui
  recouvrent les obstacles, et ces boules débordent légèrement des rectangles : le client
  reste donc toujours un peu à l'extérieur du vrai rectangle.
- **Stock** : les trois produits sont épuisés à chaque simulation, et 480 produits ont
  manqué. C'est voulu : le scénario de référence est une pénurie, avec une demande bien
  plus grande que le stock. L'invariant (stock restant + objets pris = stock de départ)
  reste exact à chaque pas.

Le chevauchement avant correction (25 à 26 cm, voir [`indicateurs.md`](indicateurs.md))
n'est pas un invariant : c'est l'intensité du contact que le client « voulait » avant que
la correction ne l'en empêche.

## Invariants qui ne s'appliquent pas

La quantité de mouvement et l'énergie ne sont pas conservées : chaque client avance par
lui-même vers son objectif (il accélère, freine et s'arrête), et la correction des
positions est une projection géométrique, pas une collision élastique. Il n'y a donc pas
de grandeur physique conservée à mesurer, et le rapport devra le dire (voir V.6).

## Conclusion

Les invariants de conservation (clients, stock) et les règles des caisses sont respectés
exactement sur les trois graines. Les contraintes géométriques sont respectées à 1,7 cm
près entre clients et exactement pour les obstacles et les bords. Si l'on veut supprimer
le reste de chevauchement, il suffit d'augmenter `MAX_SEPARATION_SWEEPS`, mais cela
augmente le temps de calcul dans les zones denses.
