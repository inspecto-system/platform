#!/bin/sh
# T-701: run the existing browser scenario against the real web app and APIs behind nginx.
set -eu

here="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)"
web="$(CDPATH='' cd -- "$here/../../../web" && (pwd -W 2>/dev/null || pwd))"
if [ ! -f "$web/e2e/live.spec.ts" ]; then
  echo 'The web clone with e2e/live.spec.ts must be next to platform.' >&2
  exit 1
fi

set -- --mount "type=bind,source=$web,target=/source,readonly"
if [ -n "${E2E_WEB_NODE_MODULES:-}" ]; then
  set -- "$@" --mount "type=volume,source=$E2E_WEB_NODE_MODULES,target=/cache/node_modules,readonly"
fi

# Match @playwright/test in web/package-lock.json so Chromium's revision matches the runner.
docker run --rm --init --network inspecto-dev_services \
  -e CI=1 -e E2E_LIVE=1 -e E2E_BASE_URL=https://nginx "$@" \
  mcr.microsoft.com/playwright:v1.65.2-noble sh -ec '
    mkdir /tmp/web-e2e
    cp /source/package.json /source/package-lock.json /source/playwright.config.ts /source/tsconfig.json /tmp/web-e2e/
    cp -R /source/e2e /tmp/web-e2e/e2e
    cd /tmp/web-e2e
    if [ -d /cache/node_modules ]; then
      ln -s /cache/node_modules node_modules
    else
      npm ci --ignore-scripts --no-audit --no-fund
    fi
    # The live scenario waits for a new account and for an asynchronous PDF job.
    cat > playwright.live.config.ts <<"CONFIG"
import config from "./playwright.config";

export default { ...config, timeout: 90_000, expect: { ...config.expect, timeout: 15_000 } };
CONFIG
    npm run test:e2e -- e2e/live.spec.ts --config=playwright.live.config.ts --project=chromium --workers=1 --reporter=list
  '
