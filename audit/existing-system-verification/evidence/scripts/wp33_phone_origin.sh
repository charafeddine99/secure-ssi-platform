#!/usr/bin/env bash
# WP-33: point the ISOLATED audit-20261121 stack at an HTTPS origin a phone can open (physical QR and face tests).
#
#   bash wp33_phone_origin.sh <scratch dir holding audit.env> https://<host>     # switch to that origin
#   bash wp33_phone_origin.sh <scratch dir holding audit.env> reset              # back to the local defaults
#
# The HTTPS origin comes from a tunnel or test host the owner chooses, e.g. `cloudflared tunnel --url
# http://localhost:29300` (prints https://<random>.trycloudflare.com). The script only writes a derived env file
# next to audit.env and recreates identity-service and api-gateway of the isolated project; it never touches
# another project, a volume or audit.env itself. Prints no secrets.
set -euo pipefail
SP=${1:?scratch dir}; TARGET=${2:?https origin or reset}
R=/c/Users/besna/OneDrive/Bureau/secure-ssi-platform
O=$R/audit/existing-system-verification/evidence/scripts/wp31.override.yml
ENV_IN=$SP/audit.env; ENV_OUT=$SP/phone.env; EXTRA=$SP/phone.override.yml
[ -f "$ENV_IN" ] || { echo "no audit.env in $SP"; exit 1; }
if [ "$TARGET" = reset ]; then
  ENV_FILE=$ENV_IN; rm -f "$ENV_OUT" "$EXTRA"
else
  [[ "$TARGET" =~ ^https://[A-Za-z0-9.-]+(:[0-9]+)?$ ]] || { echo "origin must be https://host[:port] with no path"; exit 1; }
  HOST=${TARGET#https://}; HOST=${HOST%%:*}
  grep -vE '^(IDENTITY_PUBLIC_ORIGIN|IDENTITY_WEBAUTHN_RP_ID|IDENTITY_WEBAUTHN_ORIGIN|IDENTITY_STATUS_LIST_PUBLIC_BASE_URL)=' "$ENV_IN" > "$ENV_OUT"
  { echo "IDENTITY_PUBLIC_ORIGIN=$TARGET"; echo "IDENTITY_WEBAUTHN_RP_ID=$HOST"; echo "IDENTITY_WEBAUTHN_ORIGIN=$TARGET"
    echo "IDENTITY_STATUS_LIST_PUBLIC_BASE_URL=$TARGET/api/v1/identity/status-lists"; } >> "$ENV_OUT"
  ENV_FILE=$ENV_OUT
  # keep the gateway's current origins (without an earlier phone origin) and add this one
  CURRENT=$(docker exec audit-20261121-api-gateway-1 printenv CORS_ORIGINS 2>/dev/null | tr ',' '\n' | grep -v '^https://' | paste -sd, - || true)
  printf 'services:\n  api-gateway:\n    environment:\n      CORS_ORIGINS: "%s"\n' "$TARGET${CURRENT:+,$CURRENT}" > "$EXTRA.tmp" && mv "$EXTRA.tmp" "$EXTRA"
fi
FILES=(-f docker-compose.yml -f "$O"); [ -f "$EXTRA" ] && FILES+=(-f "$EXTRA")
cd "$R"
# reset uses exactly the files the stack was started with, so every value returns to its original
docker compose -p audit-20261121 --env-file "$ENV_FILE" "${FILES[@]}" --profile biometric \
  up -d --no-deps --no-build identity-service api-gateway >/dev/null
for i in $(seq 1 40); do
  s=$(docker inspect -f '{{.State.Health.Status}}' audit-20261121-identity-service-1 2>/dev/null || true)
  g=$(docker inspect -f '{{.State.Health.Status}}' audit-20261121-api-gateway-1 2>/dev/null || true)
  [ "$s" = healthy ] && [ "$g" = healthy ] && break; sleep 3
done
echo "identity=$s gateway=$g"
echo "public origin now: $(docker exec audit-20261121-identity-service-1 printenv IDENTITY_PUBLIC_ORIGIN)"
echo "passkey RP id now: $(docker exec audit-20261121-identity-service-1 printenv IDENTITY_WEBAUTHN_RP_ID)"
