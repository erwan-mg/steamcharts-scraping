# /// script
# requires-python = ">=3.10"
# dependencies = ["pandas", "matplotlib"]
# ///
"""Utilisation de la donnée : statistiques et graphiques à partir des deux JSON.

    uv run analyse.py

Lit data/steamcharts.json (ou data/steamcharts.json.gz) et data/steam.json,
écrit les graphiques dans figures/ et les chiffres clés dans resultats.md.
"""
import gzip
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd

ICI = Path(__file__).parent
DATA = ICI / "data"
FIG = ICI / "figures"
FIG.mkdir(exist_ok=True)
plt.rcParams.update({"figure.dpi": 120, "axes.spines.top": False, "axes.spines.right": False,
                     "axes.grid": True, "grid.alpha": 0.3})
BLEU, ORANGE = "#2563eb", "#ea580c"


def charger(nom):
    f = DATA / nom
    if f.exists():
        return json.loads(f.read_text(encoding="utf-8"))
    return json.loads(gzip.decompress((DATA / (nom + ".gz")).read_bytes()).decode("utf-8"))


sc = charger("steamcharts.json")
st = charger("steam.json")

# --- Jointure des deux sources sur l'appid ----------------------------------------
jeux = pd.DataFrame([{k: v for k, v in j.items() if k not in ("historique", "last_30_days")}
                     for j in sc["jeux"]])
fiches = pd.DataFrame(st["jeux"])
fiches["metacritic_score"] = fiches["metacritic"].map(lambda m: m.get("score") if isinstance(m, dict) else None)
df = jeux.merge(fiches.drop(columns=["metacritic", "nom"]), on="appid", how="left")

hist = pd.DataFrame([{"appid": j["appid"], **m} for j in sc["jeux"] for m in (j["historique"] or [])])
hist["date"] = pd.to_datetime(hist["mois"])

vrais_jeux = df[(df["disponible"] == True) & (df["type"] == "game")]
res = []  # lignes de resultats.md


def ligne(texte):
    res.append(texte)
    print(texte)


ligne(f"# Résultats (collecte du {sc['date_collecte']})\n")
ligne(f"- {len(df)} entrées dans le classement, dont {len(vrais_jeux)} jeux disponibles "
      f"(le reste : démos, mods, logiciels, fiches retirées).")
ligne(f"- {len(hist)} mois d'historique, de {hist['mois'].min()} à {hist['mois'].max()}.")

# --- 1. Concentration : quelques jeux font l'essentiel des joueurs ---------------
total = df["current_players"].sum()
part10 = df.nsmallest(10, "position")["current_players"].sum() / total
part100 = df.nsmallest(100, "position")["current_players"].sum() / total
ligne(f"- Les 10 premiers jeux réunissent {part10:.0%} des joueurs du top 10 000, "
      f"les 100 premiers {part100:.0%}.")
mediane = df["current_players"].median()
ligne(f"- Joueurs simultanés : {df['current_players'].max():_} pour le n°1, "
      f"{mediane:_.0f} pour le jeu médian, {df['current_players'].min():_} pour le n°10 000.".replace("_", " "))

fig, ax = plt.subplots(figsize=(8, 4.5))
ax.plot(df["position"], df["current_players"], color=BLEU)
ax.set(xscale="log", yscale="log", xlabel="Position au classement (log)",
       ylabel="Joueurs simultanés (log)",
       title="Le nombre de joueurs chute très vite avec le classement")
fig.tight_layout(); fig.savefig(FIG / "1_concentration.png"); plt.close(fig)

# --- 2. Gratuit ou payant ---------------------------------------------------------
g = vrais_jeux.groupby("gratuit")["current_players"].agg(["count", "median"])
ligne(f"- Jeux gratuits : {int(g.loc[True, 'count'])}, médiane de {g.loc[True, 'median']:.0f} joueurs ; "
      f"payants : {int(g.loc[False, 'count'])}, médiane de {g.loc[False, 'median']:.0f} joueurs.")

# --- 3. Genres ---------------------------------------------------------------------
genres = vrais_jeux[["appid", "genres", "current_players"]].explode("genres").dropna(subset=["genres"])
par_genre = (genres.groupby("genres")["current_players"].agg(["count", "median"])
             .query("count >= 100").sort_values("median"))
fig, ax = plt.subplots(figsize=(8, 5))
ax.barh(par_genre.index, par_genre["median"], color=BLEU)
for i, (n, m) in enumerate(zip(par_genre["count"], par_genre["median"])):
    ax.text(m, i, f"  {n} jeux", va="center", fontsize=8, color="#555")
ax.set(xlabel="Joueurs simultanés (médiane)", title="Joueurs par genre (genres d'au moins 100 jeux)")
fig.tight_layout(); fig.savefig(FIG / "2_genres.png"); plt.close(fig)
ligne(f"- Genre à la médiane la plus haute : {par_genre.index[-1]} "
      f"({par_genre['median'].iloc[-1]:.0f} joueurs) ; la plus basse : {par_genre.index[0]} "
      f"({par_genre['median'].iloc[0]:.0f}).")

# --- 4. Note de la presse et nombre de joueurs -------------------------------------
notes = vrais_jeux.dropna(subset=["metacritic_score"])
corr = notes["metacritic_score"].rank().corr(notes["current_players"].rank())  # Spearman = Pearson sur les rangs
fig, ax = plt.subplots(figsize=(8, 4.5))
ax.scatter(notes["metacritic_score"], notes["current_players"], s=8, alpha=0.4, color=BLEU)
ax.set(yscale="log", xlabel="Note Metacritic", ylabel="Joueurs simultanés (log)",
       title=f"Note de la presse et joueurs ({len(notes)} jeux, Spearman = {corr:.2f})")
fig.tight_layout(); fig.savefig(FIG / "3_metacritic.png"); plt.close(fig)
ligne(f"- {len(notes)} jeux ont une note Metacritic ; corrélation de Spearman note / joueurs : {corr:.2f} "
      f"(lien {'faible' if abs(corr) < 0.3 else 'modéré'}).")

# --- 5. Rétention : que reste-t-il un an après la sortie ? --------------------------
# Jeux dont l'historique commence après juillet 2012 (sinon on ne voit pas leur début)
# et qui ont au moins 13 mois. Référence : le meilleur des 3 premiers mois.
h = hist.sort_values(["appid", "date"])
h["rang"] = h.groupby("appid").cumcount()
debut = h.groupby("appid")["mois"].min()
eligibles = debut[debut > "2012-07"].index
h = h[h["appid"].isin(eligibles)]
ref = h[h["rang"] <= 2].groupby("appid")["avg_players"].max()
an1 = h[h["rang"] == 12].set_index("appid")["avg_players"]
ret = (an1 / ref).dropna()
ret = ret[ref.loc[ret.index] >= 100]  # exclut les tout petits jeux, trop bruités
ligne(f"- Rétention à 12 mois ({len(ret)} jeux) : un jeu garde en médiane {ret.median():.0%} "
      f"de ses joueurs du lancement ; un quart des jeux en garde moins de {ret.quantile(0.25):.0%}.")

courbe = h[h["appid"].isin(ret.index) & (h["rang"] <= 24)].copy()
courbe["relatif"] = courbe["avg_players"] / courbe["appid"].map(ref)
med = courbe.groupby("rang")["relatif"].median()
q1, q3 = courbe.groupby("rang")["relatif"].quantile(0.25), courbe.groupby("rang")["relatif"].quantile(0.75)
fig, ax = plt.subplots(figsize=(8, 4.5))
ax.fill_between(med.index, q1, q3, color=BLEU, alpha=0.15, label="50 % des jeux")
ax.plot(med.index, med, color=BLEU, lw=2, label="Médiane")
ax.yaxis.set_major_formatter(matplotlib.ticker.PercentFormatter(1))
ax.set(xlabel="Mois depuis l'apparition sur SteamCharts",
       ylabel="Joueurs / meilleur des 3 premiers mois",
       title=f"Combien de joueurs restent après le lancement ? ({len(ret)} jeux)")
ax.legend(); fig.tight_layout(); fig.savefig(FIG / "4_retention.png"); plt.close(fig)

# --- 6. Recoupement des deux sources ------------------------------------------------
noms = df.dropna(subset=["disponible"])
noms = noms[noms["disponible"] == True]
st_noms = fiches.set_index("appid")["nom"]
diff = (noms["nom"].str.casefold().str.strip() != noms["appid"].map(st_noms).str.casefold().str.strip()).mean()
ecart = (df["current_players"] - df["playing_now"]).abs() / df["current_players"]
ligne(f"- Recoupement : {len(noms)} appid présents dans les deux sources ; {diff:.0%} ont un nom écrit "
      f"différemment (traduction, ™, majuscules). Entre le classement et la page du jeu, l'écart médian "
      f"des joueurs actuels est de {ecart.median():.0%}, car les deux pages ne sont pas relevées au même moment.")

(ICI / "resultats.md").write_text("\n".join(res) + "\n", encoding="utf-8")
print("\nFigures dans figures/, chiffres dans resultats.md")
