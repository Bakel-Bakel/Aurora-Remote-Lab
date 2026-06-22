#!/usr/bin/env bash
# Generate the gateway SSH keypair used to authenticate into session containers.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
KEY_DIR="${ROOT}/gateway/keys"
KEY_PATH="${KEY_DIR}/gateway"

mkdir -p "${KEY_DIR}"

if [[ -f "${KEY_PATH}" ]]; then
  echo "Key already exists at ${KEY_PATH} — skipping."
  exit 0
fi

ssh-keygen -t ed25519 -f "${KEY_PATH}" -N "" -C "aurora-gateway"
chmod 600 "${KEY_PATH}"
chmod 644 "${KEY_PATH}.pub"
echo "Created ${KEY_PATH} and ${KEY_PATH}.pub"
