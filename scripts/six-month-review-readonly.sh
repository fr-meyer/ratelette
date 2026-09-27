#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="${RATELETTE_REPO_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
cd "$REPO_ROOT"

LISTING_ID="${RATELETTE_LISTING_ID:-}"
PROPERTY_ID="${RATELETTE_PROPERTY_ID:-}"
PMS="${RATELETTE_PMS:-channex}"
CURRENCY="${RATELETTE_CURRENCY:-EUR}"
REVIEW_MONTHS="${RATELETTE_REVIEW_MONTHS:-6}"
EVIDENCE_DIR="${RATELETTE_EVIDENCE_DIR:-}"
RANGES_FILE="${RATELETTE_RANGES_FILE:-}"
RUN_ROOT="${RATELETTE_RUN_ROOT:-$REPO_ROOT/private}"

if [[ -z "$LISTING_ID" || "$LISTING_ID" == *[[:space:]]* ||
      ! "$PROPERTY_ID" =~ ^[123456789][0123456789]*$ ]]; then
  echo "set RATELETTE_LISTING_ID without whitespace and RATELETTE_PROPERTY_ID to a positive decimal ID without leading zeros" >&2
  exit 2
fi
if [[ -n "$EVIDENCE_DIR" ]]; then
  if [[ ! -d "$EVIDENCE_DIR" || ! -r "$EVIDENCE_DIR" || ! -x "$EVIDENCE_DIR" ]]; then
    echo "RATELETTE_EVIDENCE_DIR is unavailable" >&2
    exit 2
  fi
  RANGES_FILE="${RANGES_FILE:-$EVIDENCE_DIR/date-price-bands-v4.csv}"
fi
if [[ ! -f "$RANGES_FILE" || ! -r "$RANGES_FILE" || ! -s "$RANGES_FILE" ]]; then
  echo "set RATELETTE_RANGES_FILE or RATELETTE_EVIDENCE_DIR with a readable, nonempty ranges file" >&2
  exit 2
fi

PRICELABS_API_KEY_ENV="${PRICELABS_API_KEY_ENV:-PRICELABS_API_KEY}"
PRICELABS_API_KEY_FILE="${PRICELABS_API_KEY_FILE:-}"
PRICELABS_AUTH_PROFILE="${PRICELABS_AUTH_PROFILE:-pricelabs:default}"
PRICELABS_AUTH_PROFILES_PATH="${PRICELABS_AUTH_PROFILES_PATH:-$HOME/.openclaw/agents/main/agent/openclaw-agent.sqlite}"
OPENCLAW_CONFIG_PATH="${OPENCLAW_CONFIG_PATH:-$HOME/.openclaw/openclaw.json}"

read -r START_DATE END_DATE GENERATED_AT RUN_SLUG < <(
  REVIEW_MONTHS="$REVIEW_MONTHS" python3 - <<'PY'
from __future__ import annotations

import calendar
import os
from datetime import datetime
from zoneinfo import ZoneInfo


def add_months(now, months):
    month_index = now.month - 1 + months
    year = now.year + month_index // 12
    month = month_index % 12 + 1
    day = min(now.day, calendar.monthrange(year, month)[1])
    return now.replace(year=year, month=month, day=day)


months = int(os.environ["REVIEW_MONTHS"])
now = datetime.now(ZoneInfo("Asia/Seoul"))
start = now.date()
end = add_months(start, months)
print(start.isoformat(), end.isoformat(), now.isoformat(), now.strftime("%Y%m%d-%H%M%S-kst"))
PY
)

RUN_DIR="$RUN_ROOT/six-month-review-$RUN_SLUG"
REVIEW_DIR="$RUN_DIR/review"
umask 077
mkdir -p "$RUN_DIR"

python_json() {
  PYTHONPATH=src python3 -m ratelette.cli "$@" --format json
}

pricelabs_key_file_args=()
if [[ -s "$PRICELABS_API_KEY_FILE" ]]; then
  pricelabs_key_file_args+=(--pricelabs-api-key-file "$PRICELABS_API_KEY_FILE")
fi

PYTHONPATH=src python3 -m ratelette.provider_canary \
  --listing "$LISTING_ID" \
  --property-id "$PROPERTY_ID" \
  --pms "$PMS" \
  --stay-date "$START_DATE" \
  --currency "$CURRENCY" \
  --repo-root "$REPO_ROOT" \
  --pricelabs-api-key-env "$PRICELABS_API_KEY_ENV" \
  ${pricelabs_key_file_args[@]+"${pricelabs_key_file_args[@]}"} \
  --pricelabs-auth-profile "$PRICELABS_AUTH_PROFILE" \
  --pricelabs-auth-profiles-path "$PRICELABS_AUTH_PROFILES_PATH" \
  --openclaw-config-path "$OPENCLAW_CONFIG_PATH" \
  --output "$RUN_DIR/provider-canary.json"

mkdir -p "$REVIEW_DIR"

python_json snapshot \
  --pricelabs-live \
  --listing "$LISTING_ID" \
  --property-id "$PROPERTY_ID" \
  --pms "$PMS" \
  --observed-at "$GENERATED_AT" \
  --pricelabs-api-key-env "$PRICELABS_API_KEY_ENV" \
  ${pricelabs_key_file_args[@]+"${pricelabs_key_file_args[@]}"} \
  --pricelabs-auth-profile "$PRICELABS_AUTH_PROFILE" \
  --pricelabs-auth-profiles-path "$PRICELABS_AUTH_PROFILES_PATH" \
  --openclaw-config-path "$OPENCLAW_CONFIG_PATH" \
  --output-current-prices "$RUN_DIR/current-prices-pricelabs.csv" \
  --output-state "$RUN_DIR/pricelabs-state.json" \
  > "$RUN_DIR/pricelabs-snapshot-result.json"

RATELETTE_NOWISTAY_MCP_SERVER="ratelette-nowistay-readonly" node scripts/openclaw-nowistay-readonly-call.mjs \
  tool \
  get_calendar_ari \
  "{\"property_id\":$PROPERTY_ID,\"start_date\":\"$START_DATE\",\"end_date\":\"$END_DATE\"}" \
  "$RUN_DIR/nowistay-ari-export.json"

python_json snapshot \
  --listing "$LISTING_ID" \
  --property-id "$PROPERTY_ID" \
  --nowistay-export "$RUN_DIR/nowistay-ari-export.json" \
  --observed-at "$GENERATED_AT" \
  --output-current-prices "$RUN_DIR/current-prices-nowistay.csv" \
  --output-state "$RUN_DIR/nowistay-state.json" \
  > "$RUN_DIR/nowistay-normalize-result.json"

shopt -s nullglob
evidence_args=(--ranges "$RANGES_FILE")
if [[ -n "$EVIDENCE_DIR" ]]; then
  for tip_file in "$EVIDENCE_DIR"/airbnb-price-tips-visible-*.csv; do
    evidence_args+=(--airbnb-tips "$tip_file")
  done
fi

python_json operator \
  --six-month-review \
  --listing "$LISTING_ID" \
  --property-id "$PROPERTY_ID" \
  --pms "$PMS" \
  --pricelabs-state "$RUN_DIR/pricelabs-state.json" \
  --nowistay-state "$RUN_DIR/nowistay-state.json" \
  "${evidence_args[@]}" \
  --start-date "$START_DATE" \
  --end-date "$END_DATE" \
  --review-months "$REVIEW_MONTHS" \
  --currency "$CURRENCY" \
  --output-dir "$REVIEW_DIR" \
  --generated-at "$GENERATED_AT" \
  > "$RUN_DIR/six-month-review-result.json"

python3 - "$REVIEW_DIR/six-month-review.json" "$REVIEW_DIR/approval-package.json" "$RUN_DIR/provider-canary.json" "$RUN_DIR/summary.json" <<'PY'
from __future__ import annotations

import json
import sys
from pathlib import Path

review_path = Path(sys.argv[1])
approval_path = Path(sys.argv[2])
canary_path = Path(sys.argv[3])
summary_path = Path(sys.argv[4])
review = json.loads(review_path.read_text(encoding="utf-8"))
approval = json.loads(approval_path.read_text(encoding="utf-8"))
summary = {
    "mode": review["mode"],
    "writes_enabled": review["writes_enabled"],
    "provider_writes_enabled": review["provider_writes_enabled"],
    "window": review["window"],
    "pms": review["pms"],
    "review_summary": review["summary"],
    "approval_summary": approval["summary"],
    "provider_canary_path": str(canary_path),
    "review_path": str(review_path),
    "approval_package_path": str(approval_path),
    "markdown_path": str(review_path.with_suffix(".md")),
    "whatsapp_summary_path": str(review_path.with_name("six-month-review-whatsapp.txt")),
}
summary_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
print(json.dumps(summary, indent=2))
PY
