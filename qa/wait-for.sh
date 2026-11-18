#!/bin/sh
# Wait up to 60s for a URL to answer. Used by CI after starting a server.
for _ in $(seq 60); do curl -sf -o /dev/null "$1" && exit 0; sleep 1; done
echo "timed out waiting for $1" >&2; exit 1
