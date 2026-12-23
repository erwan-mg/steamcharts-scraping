#!/bin/sh
# Collecte complète : classement, puis historique SteamCharts et API Steam en parallèle
# (deux sites différents), puis construction des JSON. Relançable : reprend où elle s'est arrêtée.
cd "$(dirname "$0")" || exit 1
mkdir -p logs
uv run scrape.py top >> logs/top.log 2>&1 || exit 1
uv run scrape.py apps >> logs/apps.log 2>&1 &
uv run scrape.py steam >> logs/steam.log 2>&1 &
wait
uv run scrape.py build >> logs/build.log 2>&1
echo "FINI $(date '+%H:%M:%S')"
