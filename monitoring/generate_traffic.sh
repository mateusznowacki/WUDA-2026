#!/usr/bin/env bash
set -euo pipefail

BASE_URL="${BASE_URL:-http://localhost:8000}"
ITERATIONS="${ITERATIONS:-20}"
SLEEP_SECONDS="${SLEEP_SECONDS:-0.5}"

COOKIE_JAR="$(mktemp)"
trap 'rm -f "${COOKIE_JAR}"' EXIT

CURL_OPTS=(--connect-timeout 5 --max-time 15)

echo "Starting traffic generator against ${BASE_URL} (${ITERATIONS} iterations, sleep ${SLEEP_SECONDS}s)"

valid_votes=0
invalid_votes=0
not_found_hits=0

for i in $(seq 1 "${ITERATIONS}"); do
  # 1. Open question list
  index_html="$(curl "${CURL_OPTS[@]}" -sS -c "${COOKIE_JAR}" -b "${COOKIE_JAR}" -w "\n%{http_code}" "${BASE_URL}/polls/")"
  index_status="$(echo "${index_html}" | tail -n 1)"
  index_body="$(echo "${index_html}" | sed '$d')"

  qid="$(echo "${index_body}" | grep -oE 'href="/polls/[0-9]+/"' | head -n 1 | grep -oE '[0-9]+' || true)"
  if [[ -z "${qid}" ]]; then
    echo "[${i}/${ITERATIONS}] ERROR: No questions found at ${BASE_URL}/polls/ (HTTP ${index_status}). Seed at least one question first." >&2
    exit 1
  fi

  # 2. Open question detail and extract CSRF token + first choice ID
  detail_html="$(curl "${CURL_OPTS[@]}" -sS -c "${COOKIE_JAR}" -b "${COOKIE_JAR}" -w "\n%{http_code}" "${BASE_URL}/polls/${qid}/")"
  detail_status="$(echo "${detail_html}" | tail -n 1)"
  detail_body="$(echo "${detail_html}" | sed '$d')"

  csrf_token="$(echo "${detail_body}" | grep -oE 'name="csrfmiddlewaretoken" value="[^"]+"' | head -n 1 | sed -E 's/.*value="([^"]+)"/\1/' || true)"
  choice_id="$(echo "${detail_body}" | grep -oE 'name="choice"[^>]*value="[0-9]+"' | head -n 1 | sed -E 's/.*value="([0-9]+)"/\1/' || true)"

  if [[ -z "${csrf_token}" || -z "${choice_id}" ]]; then
    echo "[${i}/${ITERATIONS}] ERROR: Could not extract CSRF token or choice ID from /polls/${qid}/ (HTTP ${detail_status})." >&2
    exit 1
  fi

  # 3. Cast a valid vote (follows redirect to /polls/<qid>/results/)
  valid_status="$(curl "${CURL_OPTS[@]}" -sS -o /dev/null -L -c "${COOKIE_JAR}" -b "${COOKIE_JAR}" \
    -e "${BASE_URL}/polls/${qid}/" \
    -w "%{http_code}" \
    "${BASE_URL}/polls/${qid}/vote/" \
    --data-urlencode "csrfmiddlewaretoken=${csrf_token}" \
    --data-urlencode "choice=${choice_id}")"
  valid_votes=$((valid_votes + 1))

  # 4. Cast an invalid vote without selecting a choice (triggers polls.vote.errors + WARNING log)
  invalid_status="$(curl "${CURL_OPTS[@]}" -sS -o /dev/null -c "${COOKIE_JAR}" -b "${COOKIE_JAR}" \
    -e "${BASE_URL}/polls/${qid}/" \
    -w "%{http_code}" \
    "${BASE_URL}/polls/${qid}/vote/" \
    --data-urlencode "csrfmiddlewaretoken=${csrf_token}")"
  invalid_votes=$((invalid_votes + 1))

  # 5. Hit a non-existent URL (triggers 404)
  nf_status="$(curl "${CURL_OPTS[@]}" -sS -o /dev/null -w "%{http_code}" "${BASE_URL}/polls/does-not-exist-404/")"
  not_found_hits=$((not_found_hits + 1))

  echo "[${i}/${ITERATIONS}] qid=${qid} choice=${choice_id} | list=${index_status} detail=${detail_status} valid_vote=${valid_status} invalid_vote=${invalid_status} 404=${nf_status}"

  if [[ "${i}" -lt "${ITERATIONS}" ]]; then
    sleep "${SLEEP_SECONDS}"
  fi
done

echo "Done: ${ITERATIONS} iterations completed (valid_votes=${valid_votes}, invalid_votes=${invalid_votes}, 404_hits=${not_found_hits})."
