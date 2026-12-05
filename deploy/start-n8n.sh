#!/bin/sh
set -eu

# Apply the Git workflow before serving requests. These commands activate the
# workflow itself. The Python worker still authorizes every publication request.
n8n import:workflow --input=/workflows/kb-publication-guard.json
n8n publish:workflow --id=kb-publication-guard
exec n8n start
