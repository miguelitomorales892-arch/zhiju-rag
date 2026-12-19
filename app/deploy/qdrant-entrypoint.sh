#!/bin/sh
set -eu
: "${QDRANT__SERVICE__API_KEY:?Qdrant API key is required}"
exec ./entrypoint.sh "$@"
