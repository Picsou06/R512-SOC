# Indicateurs au cours du temps (M4)

Sous-étapes 4.2 (collecte) et 4.4 (courbes).

## Collecte (sous-étape 4.2)

À la fin de chaque pas de temps, `StoreModel._record` ajoute une ligne à `model.series`
(un tableau par indicateur, la liste est `SERIES` dans `simulation/model.py`) :

| Colonne             | Définition                                                                                  | Unité     |
| ------------------- | ------------------------------------------------------------------------------------------- | --------- |
| `time`              | Instant de fin du pas                                                                      | s         |
| `present`           | Clients dans le magasin                                                                    | clients   |
| `queuing`           | Clients dans une file de caisse (en attente ou en train de payer)                          | clients   |
| `exited`            | Clients sortis depuis le début (le débit en est la dérivée)                                | clients   |
| `contact_pairs`     | Paires écartées par la correction de position pendant le pas                               | paires    |
| `new_contacts`      | Clients qui passent de « écarté » à « en contact » pendant le pas (fréquence, voir [`contact_model.md`](contact_model.md)) | contacts  |
| `overlapping_pairs` | Paires qui se chevauchent avant correction                                                 | paires    |
| `total_intensity`   | Somme des chevauchements avant correction de ces paires (intensité)                        | m         |
| `max_intensity`     | Plus grand de ces chevauchements                                                           | m         |
| `density`           | Densité moyenne : clients présents / surface libre (magasin moins murs, rayons et caisses) | clients/m² |
| `local_density`     | Plus forte densité autour d'un client : clients à moins de 1 m de son centre (lui compris) / π × 1² | clients/m² |
| `max_pressure`      | Plus fort chevauchement total sur un seul client (somme sur ses contacts), la « pression » qu'il subit | m         |

Les grandeurs dérivées se calculent à partir de ces colonnes, sur une fenêtre glissante
(`simulation/indicators.py`) :

- fréquence des contacts = somme de `new_contacts` sur la fenêtre / durée de la fenêtre (contacts/s).
- intensité moyenne = somme de `total_intensity` / somme de `overlapping_pairs` sur la
  fenêtre, donc une moyenne sur les contacts et non sur les pas de temps, dont la plupart
  n'en ont aucun (m).
- débit à la sortie = augmentation de `exited` sur la fenêtre / durée (clients/min).

La densité moyenne seule ne suffit pas : sur la référence elle ne dépasse pas
0,05 client/m², alors que la densité locale atteint 2,6 clients/m² (8 clients dans un
disque de 1 m de rayon), devant `TOILET_PAPER` et dans les files de caisse. C'est la densité locale
qui sert pour comparer les configurations et pour le diagramme fondamental (V.4).

Export pour l'agrégation (4.3, 4.6) : `model.save_series(chemin)` écrit un CSV avec une
ligne par pas de temps, ou en ligne de commande :

```powershell
.venv\Scripts\python run.py configs/reference.json --simulate --series results/reference.csv
```

## Courbes (sous-étape 4.4)

- `indicator_figure(model)` : les indicateurs en fonction du temps, en 5 panneaux (clients
  présents, densité, fréquence des contacts, intensité, débit). `run.py --simulate` la
  sauvegarde avec le suffixe `_indicators`.
- `parameter_figure(...)` : un indicateur en fonction d'un paramètre, sur plusieurs graines
  (moyenne ± écart-type, chaque simulation en point, la valeur de la référence en
  pointillé), pour la comparaison des variantes (4.6).

Chaque figure a des axes nommés avec leurs unités, une légende, et le bas de la figure
rappelle les paramètres de la simulation (configuration, flux de clients, caisses, stock,
pas de temps, rayon, vitesse, temps de prélèvement et de paiement).

## Valeurs sur la référence (graine 1)

Mesures reprises le 1er décembre 2026, après le retrait du sens unique de l'allée
`TOILET_PAPER`, l'ajout de l'évitement différencié par profil et de la recherche d'un
autre produit en cas de blocage (5.1 et 5.3), puis la correction de 5.1 qui ne met plus à
l'échelle le rayon de détection par la prudence, seulement la force de réaction (voir
[`contact_model.md`](contact_model.md)).

| Indicateur                         | Valeur                                                               |
| ----------------------------------- | --------------------------------------------------------------------- |
| Clients présents                   | pic de 55 vers 132 s, puis diminue (27 vers 250 s)                   |
| Densité moyenne / locale maximale  | 0,05 / 2,6 clients/m²                                                |
| Fréquence des contacts             | 3 à 8 nouveaux contacts/s                                            |
| Intensité moyenne des contacts     | 4 à 7 cm avant correction                                            |
| Pression maximale (`max_pressure`) | jusqu'à 45 cm cumulés, 14 cm en moyenne pour un client qui en a subi |
| Débit à la sortie                  | jusqu'à 72 clients/min                                               |

Le chevauchement avant correction atteint un maximum de 30 cm sur cette graine
(`max_intensity`, voir la figure) : c'est l'intensité du contact que le client « voulait »
avant que la correction ne l'en empêche, pas le chevauchement restant (moins de 2 cm au pire,
voir [`validation_invariants.md`](validation_invariants.md)).
