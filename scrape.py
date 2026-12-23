# /// script
# requires-python = ">=3.10"
# dependencies = ["httpx", "beautifulsoup4"]
# ///
"""Collecte SteamCharts (top 10 000 + historique) et API Steam (infos des jeux).

Étapes, à lancer dans l'ordre :
    uv run scrape.py top      # 400 pages de classement SteamCharts (~7 min)
    uv run scrape.py apps     # 1 page d'historique par jeu (~3 h)
    uv run scrape.py steam    # 1 appel API Steam par jeu (~4 h 30, peut tourner en même temps que apps)
    uv run scrape.py build    # construit data/steamcharts.json et data/steam.json

Chaque réponse est enregistrée telle quelle dans raw/ : relancer une étape reprend là où elle
s'était arrêtée, et build peut être relancé sans rien re-télécharger.
Option --limit N pour tester sur les N premiers jeux.
"""
import argparse
import gzip
import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

import httpx
from bs4 import BeautifulSoup

ICI = Path(__file__).parent
RAW = ICI / "raw"
DATA = ICI / "data"
UA = "Mozilla/5.0 (projet etudiant de scraping, usage academique)"

NB_PAGES_TOP = 400  # 25 jeux par page -> 10 000 jeux
PAUSE_STEAMCHARTS = 1.0  # secondes entre deux requêtes (classement)
TAILLE_LOT_STEAMCHARTS = 10  # historique : 10 requêtes en parallèle...
PAUSE_LOT_STEAMCHARTS = 2.0  # ...puis une pause, soit ~3 à 4 requêtes / s
PAUSE_ALERTE_STEAMCHARTS = 120  # pause si un lot reçoit une erreur (429, 5xx, réseau)
INTERVALLE_STEAM_API = 1.6  # 1 requête toutes les 1,6 s = ~187 / 5 min, sous la limite d'environ 200 / 5 min


def ecrire_brut(f, texte):
    """Écriture atomique : un arrêt en pleine écriture ne laisse jamais de fichier tronqué."""
    tmp = f.with_name(f.name + ".tmp")
    tmp.write_bytes(gzip.compress(texte.encode("utf-8")))
    tmp.replace(f)


def lire_brut(f):
    return gzip.decompress(f.read_bytes()).decode("utf-8")


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def telecharger(client, url, pause, accepter=lambda r: True, essais=6):
    """GET poli : pause avant chaque requête, nouvel essai avec délai croissant
    sur erreur réseau, 429 ou 5xx. Renvoie la réponse, ou None après tous les essais."""
    attente = 30
    for essai in range(1, essais + 1):
        time.sleep(pause)
        try:
            r = client.get(url)
        except httpx.HTTPError as e:
            log(f"  erreur réseau ({e.__class__.__name__}) sur {url}, essai {essai}")
        else:
            if r.status_code == 200 and accepter(r):
                return r
            if r.status_code == 404:
                return r
            log(f"  HTTP {r.status_code} sur {url}, essai {essai}, pause {attente}s")
        time.sleep(attente)
        attente = min(attente * 2, 600)
    log(f"  ABANDON {url}")
    return None


# --- Étape 1 : classement -----------------------------------------------------

def etape_top(limit):
    dossier = RAW / "steamcharts_top"
    dossier.mkdir(parents=True, exist_ok=True)
    nb_pages = min(NB_PAGES_TOP, -(-limit // 25)) if limit else NB_PAGES_TOP
    with httpx.Client(headers={"User-Agent": UA}, timeout=30) as client:
        for p in range(1, nb_pages + 1):
            f = dossier / f"p{p:03d}.html.gz"
            if f.exists():
                continue
            r = telecharger(client, f"https://steamcharts.com/top/p.{p}", PAUSE_STEAMCHARTS,
                            accepter=lambda r: 'id="top-games"' in r.text)
            if r is not None and r.status_code == 200:
                ecrire_brut(f, r.text)
            if p % 20 == 0:
                log(f"top : page {p}/{nb_pages}")
    log("top : terminé")


def lire_top():
    """Lignes du classement, triées par position."""
    jeux = []
    for f in sorted((RAW / "steamcharts_top").glob("p*.html.gz")):
        soup = BeautifulSoup(lire_brut(f), "html.parser")
        for tr in soup.select("#top-games tbody tr"):
            td = tr.find_all("td")
            lien = tr.select_one("td.game-name a")
            if len(td) < 6 or lien is None:
                continue
            jeux.append({
                "appid": int(lien["href"].rstrip("/").split("/")[-1]),
                "nom": lien.get_text(strip=True),
                "position": int(td[0].get_text(strip=True).rstrip(".")),
                "current_players": entier(td[2].get_text()),
                "peak_players_30j": entier(td[4].get_text()),
                "heures_jouees_30j": entier(td[5].get_text()),
            })
    jeux.sort(key=lambda j: j["position"])
    return jeux


def appids(limit):
    ids = [j["appid"] for j in lire_top()]
    if not ids:
        sys.exit("Aucun jeu dans raw/steamcharts_top : lancez d'abord « uv run scrape.py top ».")
    return ids[:limit] if limit else ids


# --- Étape 2 : historique SteamCharts --------------------------------------------

def etape_apps(limit):
    """Lots de TAILLE_LOT_STEAMCHARTS requêtes en parallèle, pause entre les lots,
    et longue pause dès qu'un lot reçoit une erreur, pour ne pas se faire bloquer."""
    dossier = RAW / "steamcharts_app"
    dossier.mkdir(parents=True, exist_ok=True)
    ids = appids(limit)
    a_faire = [a for a in ids if not (dossier / f"{a}.html.gz").exists()]
    log(f"apps : {len(ids) - len(a_faire)} déjà en cache, {len(a_faire)} à télécharger")

    def une_page(client, appid):
        """Un seul essai : les erreurs sont gérées au niveau du lot."""
        try:
            r = client.get(f"https://steamcharts.com/app/{appid}")
        except httpx.HTTPError as e:
            return appid, e.__class__.__name__
        if r.status_code == 200 and 'id="app-title"' in r.text:
            ecrire_brut(dossier / f"{appid}.html.gz", r.text)
            return appid, None
        return appid, None if r.status_code == 404 else f"HTTP {r.status_code}"

    echecs = {}
    with httpx.Client(headers={"User-Agent": UA}, timeout=30) as client, \
            ThreadPoolExecutor(TAILLE_LOT_STEAMCHARTS) as pool:
        file_attente = list(a_faire)
        fait = 0
        while file_attente:
            lot, file_attente = file_attente[:TAILLE_LOT_STEAMCHARTS], file_attente[TAILLE_LOT_STEAMCHARTS:]
            erreurs = [(a, e) for a, e in pool.map(lambda a: une_page(client, a), lot) if e]
            fait += len(lot) - len(erreurs)
            if erreurs:
                for a, e in erreurs:
                    echecs[a] = echecs.get(a, 0) + 1
                    if echecs[a] < 4:
                        file_attente.append(a)  # réessayé plus tard
                    else:
                        log(f"  ABANDON appid {a} ({e})")
                log(f"  {len(erreurs)} erreur(s) dans le lot ({erreurs[0][1]}) : "
                    f"pause de {PAUSE_ALERTE_STEAMCHARTS} s")
                time.sleep(PAUSE_ALERTE_STEAMCHARTS)
            else:
                time.sleep(PAUSE_LOT_STEAMCHARTS)
            if fait // 100 != (fait - len(lot)) // 100:
                log(f"apps : {fait}/{len(a_faire)}")
    log("apps : terminé")


# --- Étape 3 : API Steam ---------------------------------------------------------

def etape_steam(limit):
    dossier = RAW / "steam_api"
    dossier.mkdir(parents=True, exist_ok=True)
    ids = appids(limit)

    def json_valide(r):
        # Quand Steam limite le débit, il répond parfois 200 avec un corps « null ».
        try:
            return isinstance(r.json(), dict)
        except ValueError:
            return False

    with httpx.Client(headers={"User-Agent": UA}, timeout=30) as client:
        for i, appid in enumerate(ids, 1):
            f = dossier / f"{appid}.json.gz"
            if not f.exists():
                debut = time.monotonic()
                url = f"https://store.steampowered.com/api/appdetails?appids={appid}&cc=fr&l=french"
                r = telecharger(client, url, 0, accepter=json_valide)
                if r is not None and r.status_code == 200:
                    ecrire_brut(f, r.text)
                # Cadence fixe : le temps de réponse compte dans l'intervalle.
                time.sleep(max(0.0, INTERVALLE_STEAM_API - (time.monotonic() - debut)))
            if i % 100 == 0:
                log(f"steam : {i}/{len(ids)}")
    log("steam : terminé")


# --- Étape 4 : construction des JSON ---------------------------------------------

def entier(texte):
    t = texte.strip().replace(",", "")
    return int(float(t)) if t and t != "-" else None


def decimal(texte):
    t = texte.strip().replace(",", "").replace("%", "").replace("+", "")
    return float(t) if t and t != "-" else None


MOIS_EN = {m: i for i, m in enumerate(["January", "February", "March", "April", "May", "June", "July",
                                       "August", "September", "October", "November", "December"], 1)}


def lire_app(appid):
    f = RAW / "steamcharts_app" / f"{appid}.html.gz"
    if not f.exists():
        return None
    soup = BeautifulSoup(lire_brut(f), "html.parser")
    stats = [entier(s.get_text()) for s in soup.select("div.app-stat span.num")]
    historique, last_30 = [], None
    for tr in soup.select("table.common-table tbody tr"):
        td = [c.get_text(strip=True) for c in tr.find_all("td")]
        if len(td) < 5:
            continue
        ligne = {"avg_players": decimal(td[1]), "gain": decimal(td[2]),
                 "gain_pct": decimal(td[3]), "peak_players": entier(td[4])}
        if td[0] == "Last 30 Days":
            last_30 = ligne
            continue
        nom_mois, annee = td[0].split()
        historique.append({"mois": f"{annee}-{MOIS_EN[nom_mois]:02d}", **ligne})
    return {
        "playing_now": stats[0] if len(stats) > 0 else None,
        "peak_24h": stats[1] if len(stats) > 1 else None,
        "peak_all_time": stats[2] if len(stats) > 2 else None,
        "last_30_days": last_30,
        "historique": historique,
    }


MOIS_FR = {"janv": 1, "févr": 2, "fevr": 2, "aout": 8, "dec": 12, "mars": 3, "avr": 4, "mai": 5, "juin": 6, "juil": 7,
           "août": 8, "sept": 9, "oct": 10, "nov": 11, "déc": 12}


def date_fr(texte):
    """« 24 févr. 2022 » -> « 2022-02-24 » ; None si la date n'est pas complète (« T4 2026 », « Bientôt »)."""
    m = re.fullmatch(r"(\d{1,2}) (\w+)\.? (\d{4})", (texte or "").strip())
    if not m or m.group(2) not in MOIS_FR:
        return None
    return date(int(m.group(3)), MOIS_FR[m.group(2)], int(m.group(1))).isoformat()


def lire_steam(appid):
    f = RAW / "steam_api" / f"{appid}.json.gz"
    if not f.exists():
        return None
    brut = json.loads(lire_brut(f)).get(str(appid)) or {}
    if not brut.get("success"):
        return {"appid": appid, "disponible": False}
    d = brut["data"]
    prix = d.get("price_overview") or {}
    mc = d.get("metacritic") or {}
    sortie = d.get("release_date") or {}
    return {
        "appid": appid,
        "disponible": True,
        "nom": d.get("name"),
        "type": d.get("type"),
        "developpeurs": d.get("developers") or [],
        "editeurs": d.get("publishers") or [],
        "date_sortie": date_fr(sortie.get("date")),
        "date_sortie_brute": sortie.get("date"),
        "gratuit": bool(d.get("is_free")),
        "prix_eur": prix["final"] / 100 if prix.get("currency") == "EUR" else None,
        "genres": [g["description"] for g in d.get("genres") or []],
        "plateformes": d.get("platforms") or {},
        "metacritic": {"score": mc.get("score"), "url": mc.get("url")},
        # Compteur renvoyé tel quel par Steam : il ne correspond pas au nombre total d'avis
        # affiché sur la page du jeu (14 396 pour Dota 2). À utiliser avec prudence.
        "recommandations_steam": (d.get("recommendations") or {}).get("total"),
    }


def etape_build(limit):
    DATA.mkdir(exist_ok=True)
    top = lire_top()
    if limit:
        top = top[:limit]
    aujourd_hui = date.today().isoformat()

    jeux_sc, manquants_sc = [], 0
    for j in top:
        page = lire_app(j["appid"])
        manquants_sc += page is None
        jeux_sc.append({**j, **(page or {"historique": None})})
    ecrire(DATA / "steamcharts.json", {"source": "steamcharts.com", "date_collecte": aujourd_hui,
                                       "nb_jeux": len(jeux_sc), "jeux": jeux_sc})

    jeux_st, manquants_st = [], 0
    for j in top:
        info = lire_steam(j["appid"])
        manquants_st += info is None
        if info is not None:
            jeux_st.append(info)
    ecrire(DATA / "steam.json", {"source": "store.steampowered.com/api/appdetails",
                                 "date_collecte": aujourd_hui, "nb_jeux": len(jeux_st), "jeux": jeux_st})

    log(f"build : {len(jeux_sc)} jeux SteamCharts ({manquants_sc} sans historique), "
        f"{len(jeux_st)} fiches Steam ({manquants_st} manquantes, "
        f"{sum(not x['disponible'] for x in jeux_st)} indisponibles)")


def ecrire(chemin, donnees):
    chemin.write_text(json.dumps(donnees, ensure_ascii=False, indent=2), encoding="utf-8")
    log(f"écrit {chemin.relative_to(ICI)}")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("etape", choices=["top", "apps", "steam", "build"])
    p.add_argument("--limit", type=int, default=0, help="ne traiter que les N premiers jeux (test)")
    a = p.parse_args()
    {"top": etape_top, "apps": etape_apps, "steam": etape_steam, "build": etape_build}[a.etape](a.limit)
