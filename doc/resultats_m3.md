# Résultats : choix de la configuration de référence (3.4, 3.5)

Résultats du balayage sur le stock et le rythme d'entrée, à partir desquels la
configuration de référence (`configs/reference.json`) est figée.

## Commande

```powershell
.venv\Scripts\python sweep.py --stock-factors 1 0.5 2 --intervals 1.5 1 3 --seeds 2 --max-duration 1200
```

200 clients, stock de départ `TOILET_PAPER` 50, `POKEMON` 47, `AIR_CONDITIONER` 23 (facteur
×1 : valeurs de la référence). Invariants contrôlés à chaque pas (voir
[`validation_invariants.md`](validation_invariants.md)) : 0 erreur sur tous les points du
balayage.

## Résultats (moyenne sur 2 graines)

| Stock | Intervalle (s) | Durée (s) | Acheteurs / 200 | Attente en caisse moy. (max) | File max | Contacts / client | Présents max | Non sortis |
| ----- | --------------- | --------- | ---------------- | ------------------------------ | -------- | ------------------ | -------------- | ----------- |
| ×0,5  | 1               | 251       | 37                | 13,6 s (34,3 s)                | 5        | 9,6                | 69             | 0           |
| ×0,5  | 1,5             | 346       | 36                | 8,3 s (28,8 s)                 | 4        | 7,1                | 50             | 0           |
| ×0,5  | 3               | 639       | 36,5              | 2,3 s (13,7 s)                 | 3        | 4,2                | 25             | 0           |
| ×1    | 1               | 252       | 72,5              | 26,4 s (52,6 s)                | 7        | 10,4                | 87             | 0           |
| **×1**    | **1,5**             | **352**       | **70,5**              | **16 s (40,6 s)**                   | **6**        | **7,8**                 | **57**             | **0**           |
| ×1    | 3               | 640       | 73,5              | 1,6 s (13,1 s)                 | 3        | 3,8                | 25             | 0           |
| ×2    | 1               | 1200*     | 138               | 50,5 s (98,6 s)                | 12       | 13,7                | 115            | 29*         |
| ×2    | 1,5             | 351       | 141,5             | 30 s (71,3 s)                  | 9        | 8,6                | 70             | 0           |
| ×2    | 3               | 644       | 146,5             | 1,5 s (13,7 s)                 | 3        | 4,3                | 25             | 0           |

\* Plafonné à 1200 s sans que tous les clients soient sortis (file qui ne se résorbe pas) :
voir plus bas.

Ligne en gras : la configuration de référence actuelle (stock ×1, intervalle 1,5 s).

## Lecture

- **L'intervalle fixe l'intensité du pic** : à stock égal, diviser l'intervalle par 1,5
  (1,5 s → 1 s) augmente nettement les contacts par client (+33 % à stock ×1) et l'attente
  en caisse (+65 %), alors que le multiplier par 2 (1,5 s → 3 s) écrase le pic (file à 3
  clients au plus, contacts divisés par 2) : les clients entrent trop progressivement pour
  former une vraie affluence, ce qui ne répond plus à la problématique (« pic d'affluence »).
- **Le stock fixe le nombre de clients concernés par la pénurie**, pas l'intensité du pic :
  à intervalle égal, la part d'acheteurs passe de 18 % (×0,5) à 35 % (×1) à 70 % (×2), mais
  la forme des courbes (file, contacts par client) ne change que modérément entre ×0,5 et
  ×1.
- **×2 à intervalle 1 s ne termine pas en 1200 s** : la file de caisse grossit plus vite
  qu'elle ne se vide (12 clients en attente au plus, 98,6 s d'attente), donc 29 clients sur
  200 ne sont toujours pas sortis au bout de 1200 s simulées. Ce point confirme que
  l'intervalle 1 s est trop rapide pour rester robuste si un autre paramètre change (plus de
  stock, moins de caisses) : il ne laisse aucune marge.

## Choix retenu

La configuration de référence garde le stock et l'intervalle déjà en place
(`parameters` et `client_flow` de `configs/reference.json`) :

- **Stock de départ ×1** (`TOILET_PAPER` 50, `POKEMON` 47, `AIR_CONDITIONER` 23) : part
  d'acheteurs 35 %, donc une vraie pénurie (la plupart repartent sans le produit) sans
  vider le magasin en quelques clients.
- **Intervalle d'entrée 1,5 s** : forme un pic net (file jusqu'à 6 clients, 7,8 contacts par
  client, 57 clients présents au plus) qui reste dans l'ordre de grandeur attendu pour un
  magasin de 30 × 24 m, sans jamais traîner (640 s avec l'intervalle 3 s, contre 352 s) ni
  décrocher comme ×2/1 s.

Ce couple reste correct pour les trois valeurs de stock testées (×0,5, ×1, ×2) : il n'est
pas sur le fil comme l'intervalle 1 s, qui échoue dès que le stock double. C'est ce qui le
rend robuste pour la suite (M4, puis M5 si le stock ou le rythme d'entrée sont repris).

## Mise à jour (1er décembre 2026, après le retrait du sens unique de l'allée)

Ce balayage a été fait avec un sens unique forcé dans l'allée `TOILET_PAPER`, retiré depuis
(voir le blocage qu'il posait et son remplacement dans
[`validation_invariants.md`](validation_invariants.md)). Sur la configuration actuelle
(sens unique retiré, évitement différencié par profil, sous-étape 5.1, la recherche d'un
autre produit en cas de blocage, 5.3, ne s'est finalement jamais déclenchée sur la
référence, voir [`contact_model.md`](contact_model.md)), la référence (stock ×1,
intervalle 1,5 s) donne des résultats très proches : 334 à 341 s (contre 352 s), 70 à 76
acheteurs sur 200. Le choix retenu ci-dessus reste valable.
