#!/bin/zsh
# Starts Docker (OrbStack) if needed, then the app, then opens it in the browser.
cd "${0:A:h}" || exit 1
export PATH="$PATH:/usr/local/bin:/opt/homebrew/bin:$HOME/.orbstack/bin"
url=http://127.0.0.1:8791/
if ! docker info >/dev/null 2>&1; then
  echo "Starting OrbStack..."
  open -a OrbStack
  for i in {1..60}; do docker info >/dev/null 2>&1 && break; sleep 1; done
fi
docker compose up -d || { echo "Could not start. Check that OrbStack is running, then try again."; exit 1; }
for i in {1..30}; do curl -sf "$url" >/dev/null && break; sleep 0.5; done
open "$url"
echo "Expenses is running at $url  You can close this window."
