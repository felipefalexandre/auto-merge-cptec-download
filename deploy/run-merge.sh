#!/usr/bin/env bash
# Wrapper para cron/systemd.
#
# Variáveis (ambiente ou /etc/merge-cptec.env):
#   APP_DIR          diretório do repositório (padrão: /opt/auto-merge-cptec)
#   OUTPUT_DIR       diretório dos NetCDF (padrão: /dados/merge)
#   MERGE_LONLATBOX  recorte opcional "oeste leste sul norte"
#   MERGE_POLYGON    recorte opcional (GeoJSON/Shapefile/WKT)
#
# Argumentos extras são repassados para a CLI, por exemplo:
#   ./run-merge.sh --date 2026-12-01
set -euo pipefail

APP_DIR="${APP_DIR:-/opt/auto-merge-cptec}"
OUTPUT_DIR="${OUTPUT_DIR:-/dados/merge}"
PYTHON_BIN="${PYTHON_BIN:-$APP_DIR/.venv/bin/python}"

mkdir -p "$OUTPUT_DIR"

CLIP_ARGS=()
if [[ -n "${MERGE_LONLATBOX:-}" ]]; then
  read -r -a BOX <<< "$MERGE_LONLATBOX"
  CLIP_ARGS+=(--lonlatbox "${BOX[@]}")
fi
if [[ -n "${MERGE_POLYGON:-}" ]]; then
  CLIP_ARGS+=(--polygon "$MERGE_POLYGON")
fi

cd "$APP_DIR"
exec "$PYTHON_BIN" -m mergecptec \
  --output-dir "$OUTPUT_DIR" \
  --append \
  --log-file "$OUTPUT_DIR/merge-cptec.log" \
  "${CLIP_ARGS[@]}" \
  "$@"
