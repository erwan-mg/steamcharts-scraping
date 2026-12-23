# Scraping SteamCharts × Steam

Collecte des **10 000 jeux les plus joués sur Steam** selon [SteamCharts](https://steamcharts.com) : classement, nombre de joueurs et historique mensuel depuis 2012. Les fiches de ces jeux sont ensuite récupérées sur l'API publique du magasin Steam : genres, prix, date de sortie, note Metacritic.

Collecte du 8 décembre 2026 : 10 000 jeux et 600 796 mois d'historique (juillet 2012 à novembre 2026).

## Contenu du dépôt

| Fichier | Rôle |
|---|---|
| `scrape.py` | Le scraper : 4 étapes `top`, `apps`, `steam`, `build` |
| `lancer_tout.sh` | Lance la collecte complète dans le bon ordre |
| `analyse.py` | Statistiques et graphiques tirés des données (partie 4) |
| `data/steamcharts.json.gz` | Données SteamCharts (compressées : 104 Mo une fois décompressées) |
| `data/steam.json` | Fiches des jeux issues de l'API Steam |
| `figures/`, `resultats.md` | Sorties de `analyse.py` |

## Lancer

Il suffit d'installer [uv](https://docs.astral.sh/uv/). Les dépendances (`httpx`, `beautifulsoup4`, `pandas`, `matplotlib`) sont déclarées en tête de chaque script et s'installent toutes seules.

```sh
sh lancer_tout.sh             # collecte complète, environ 4 h 30, relançable
uv run scrape.py top --limit 50   # ou une étape à la fois, ici un test sur 50 jeux
uv run analyse.py             # statistiques et graphiques
```

Pour lire les données sans relancer la collecte : `gunzip -k data/steamcharts.json.gz` (`analyse.py` lit aussi la version compressée).

---

## 1. Le site et les données

**SteamCharts** suit depuis juillet 2012 le nombre de joueurs connectés en même temps sur chaque jeu Steam. Il interroge l'API de Steam toutes les heures. Il publie un classement paginé et, pour chaque jeu, un tableau mois par mois. Il n'a pas d'API publique : on scrape son HTML.

**Le magasin Steam** donne, pour chaque jeu, une fiche JSON via `store.steampowered.com/api/appdetails`.

Les deux sources ont la même clé : l'**`appid`**, le numéro Steam du jeu (`730` pour Counter-Strike 2). On le lit dans les liens du classement SteamCharts (`/app/730`).

### `data/steamcharts.json`

En-tête : `source` (str), `date_collecte` (str), `nb_jeux` (int), puis `jeux` (list de dict), avec une entrée par jeu :

| Donnée | Format | Exemple | Où sur le site |
|---|---|---|---|
| `appid` | int | `730` | Lien du jeu dans le classement |
| `nom` | str | `"Counter-Strike 2"` | Classement |
| `position` | int | `1` | Classement |
| `current_players` | int | `1141433` | Classement, colonne *Current Players* |
| `peak_players_30j` | int | `1299961` | Classement, colonne *Peak Players* |
| `heures_jouees_30j` | int | `559009219` | Classement, colonne *Hours Played* |
| `playing_now` | int ou null | `1028344` | Page du jeu, en-tête |
| `peak_24h` | int ou null | `1141433` | Page du jeu, en-tête |
| `peak_all_time` | int ou null | `1818368` | Page du jeu, en-tête |
| `last_30_days` | dict ou null | `{"avg_players": 759523.4, "gain": 702.1, "gain_pct": 0.09, "peak_players": 1299961}` | Page du jeu, 1re ligne du tableau |
| `historique` | list de dict, ou null | voir ci-dessous | Page du jeu, tableau mensuel |

Chaque élément de `historique` correspond à un mois :

| Donnée | Format | Exemple |
|---|---|---|
| `mois` | str (`AAAA-MM`) | `"2026-11"` |
| `avg_players` | float | `758821.31` |
| `gain` | float ou null | `-38502.83` |
| `gain_pct` | float ou null | `-4.83` |
| `peak_players` | int | `1300237` |

### `data/steam.json`

Même en-tête, puis `jeux` (list de dict) :

| Donnée | Format | Exemple |
|---|---|---|
| `appid` | int | `730` |
| `disponible` | bool | `true` (`false` : fiche retirée ou non vendue en France, les autres champs sont alors absents) |
| `nom` | str | `"Counter-Strike 2"` |
| `type` | str | `"game"`, `"demo"`, `"mod"`… |
| `developpeurs`, `editeurs` | list de str | `["Valve"]` |
| `date_sortie` | str (`AAAA-MM-JJ`) ou null | `"2012-08-21"` |
| `date_sortie_brute` | str | `"21 aout 2012"` |
| `gratuit` | bool | `true` |
| `prix_eur` | float ou null | `19.99` (prix affiché le jour de la collecte, promotion comprise) |
| `genres` | list de str | `["Action", "Free-to-play"]` |
| `plateformes` | dict de bool | `{"windows": true, "mac": false, "linux": true}` |
| `metacritic` | dict | `{"score": 90, "url": "https://www.metacritic.com/…"}` (valeurs null sans note) |
| `recommandations_steam` | int ou null | `5378617` |

## 2. Processus de scraping

Le programme passe par 4 étapes (`scrape.py`). Chaque réponse est enregistrée brute et compressée dans `raw/` avant d'être lue.

1. **`top`, le point d'entrée :** `https://steamcharts.com/top/p.1`. On boucle de `p.1` à `p.400`, à 25 jeux par page, avec 1 s de pause entre deux pages. Chaque ligne de `#top-games` donne la position, le nom, les joueurs et, dans le lien `td.game-name a`, l'`appid`.
2. **`apps` :** pour chaque `appid` du classement, on ouvre `https://steamcharts.com/app/<appid>`. On lit l'en-tête (`div.app-stat`) et chaque ligne du tableau `table.common-table` : une ligne par mois. Les requêtes partent par lots de 10 en parallèle, avec 2 s de pause entre les lots (environ 3 à 4 requêtes par seconde), soit environ 3 h.
3. **`steam` :** pour chaque `appid`, on appelle `https://store.steampowered.com/api/appdetails?appids=<appid>&cc=fr&l=french`, à raison d'une requête toutes les 1,6 s (environ 4 h 30). Cette étape tourne en même temps que `apps`, puisque ce sont deux sites différents.
4. **`build` :** relit `raw/` sans rien télécharger, transforme le texte en nombres (`"1,028,344"` → `1028344`, `"November 2026"` → `"2026-11"`, `"21 aout 2012"` → `"2012-08-21"`) et écrit les deux JSON.

`lancer_tout.sh` enchaîne `top`, puis `apps` et `steam` en parallèle, puis `build`, et garde les journaux dans `logs/`.

## 3. Limites rencontrées et solutions

| Problème | Solution |
|---|---|
| Collecte de plus de 4 h, qui peut être coupée | Chaque réponse est enregistrée dans `raw/` dès réception, et on saute ce qui est déjà téléchargé : relancer reprend où on en était. L'écriture passe par un fichier temporaire, donc un arrêt brutal ne laisse pas de fichier tronqué. |
| Ne pas surcharger les sites, ni se faire bloquer | Pauses fixes, `User-Agent` qui annonce un projet étudiant. En cas d'erreur 429, 5xx ou réseau, on fait une pause de 30 s à 10 min, puis on réessaie. Pour SteamCharts, une erreur dans un lot déclenche une pause de 2 min. |
| L'API Steam limite à environ 200 requêtes par 5 min | Cadence d'une requête toutes les 1,6 s. Quand elle sature, Steam répond parfois `200` avec le corps `null` : on vérifie que la réponse est bien un objet JSON avant de l'accepter. |
| Durée totale | Les deux sites sont interrogés en parallèle : 4 h 30 au lieu de 7 h 30. |
| Dates en français, parfois incomplètes (`"aout"`, `"T4 2026"`, `"Bientôt"`) | Table des mois français, avec et sans accents. `date_sortie` vaut `null` si la date n'est pas complète, et le texte d'origine est gardé dans `date_sortie_brute`. |
| Nombres écrits comme du texte (`"1,028,344"`, `"+0.09%"`, `"-"`) | Fonctions `entier()` et `decimal()`. `"-"` devient `null`, par exemple le gain du premier mois d'un jeu. |
| Les avis des joueurs (`appreviews`) redirigeaient vers l'accueil de Steam | Source abandonnée. `recommandations_steam` ne correspond pas au nombre d'avis affiché sur la page (14 396 pour Dota 2) : à utiliser avec prudence. |
| Le top 10 000 ne contient pas que des jeux | 9 452 jeux disponibles ; le reste : 277 démos, 33 mods, quelques logiciels, et 223 fiches indisponibles (par exemple l'appid 480, une application de test de Valve). Le champ `type` permet de filtrer. |
| `steamcharts.json` fait 104 Mo, au-dessus de la limite de 100 Mo de GitHub | Fichier compressé en gzip (10 Mo). |
| SteamDB, plus complet, interdit le scraping dans sa FAQ | Non utilisé. SteamCharts n'a pas de `robots.txt`, et celui de Steam n'interdit pas `/api/`. |

À garder en tête pour lire les données :
- **Photo à un instant donné :** `position` et `current_players` datent du classement, `playing_now` de la page du jeu, relevée quelques heures plus tard. L'écart médian entre les deux est de 5 %.
- **Joueurs simultanés, pas joueurs uniques,** et seulement sur Steam.
- **Historique limité :** il commence au plus tôt en juillet 2012. Un jeu apparu sur SteamCharts depuis moins d'un mois a un `historique` vide, et 6 jeux dont la page n'a pas pu être lue ont `historique: null`.
- **Biais du survivant :** seuls les jeux encore dans le top aujourd'hui sont présents.

## 4. Utilisation de la donnée

`analyse.py` relie les deux fichiers par `appid`, puis produit des statistiques (`resultats.md`) et quatre graphiques. Les chiffres ci-dessous portent sur les 9 452 jeux disponibles, ou sur tout le top 10 000 pour la concentration.

**Quelques jeux font l'essentiel des joueurs.** Les 10 premiers réunissent 39 % des joueurs du top 10 000, et les 100 premiers 69 %. Le jeu médian n'a que 29 joueurs connectés.

![Concentration](figures/1_concentration.png)

**Gratuit et multijoueur attirent plus.** Les jeux gratuits ont une médiane de 55 joueurs, contre 28 pour les payants. Le genre « Massivement multijoueur » arrive en tête (82), devant « Free-to-play ».

![Genres](figures/2_genres.png)

**Une bonne note de la presse aide, sans suffire.** Pour les 1 844 jeux notés sur Metacritic, la corrélation de Spearman entre note et joueurs est de 0,35 : un lien modéré, avec beaucoup de jeux bien notés mais peu joués.

![Metacritic](figures/3_metacritic.png)

**La plupart des jeux perdent vite leurs joueurs.** Pour 4 202 jeux, on compare chaque mois au meilleur des trois premiers mois sur SteamCharts. Un an après, un jeu garde en médiane 19 % de ses joueurs, et un quart en gardent moins de 9 %. L'essentiel de la baisse a lieu dans les trois premiers mois.

![Rétention](figures/4_retention.png)

Méthode de la rétention : on retient les jeux apparus après juillet 2012 (sinon leur lancement n'est pas visible), qui ont au moins 13 mois d'historique et au moins 100 joueurs au lancement. Le meilleur des 3 premiers mois sert de référence, car le premier mois est souvent incomplet.
