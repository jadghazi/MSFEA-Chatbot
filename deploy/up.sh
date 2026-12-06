#!/usr/bin/env bash
# First install and updates behind the site's existing reverse proxy.
set -euo pipefail
cd -- "$(dirname -- "$0")/.."
umask 077

case "${1:-prod}" in
    prod) compose_file=docker-compose.prod.yml ;;
    dev) compose_file=docker-compose.dev.yml ;;
    *) echo 'Usage: bash deploy/up.sh [prod|dev]' >&2; exit 2 ;;
esac

compose() { docker compose -f "$compose_file" "$@"; }

# Only one launcher should initialize credentials or migrate this checkout at a time.
lock=.env.bootstrap.lock
if ! mkdir -- "$lock"; then
    echo 'Another setup is running. If it was interrupted, remove the empty .env.bootstrap.lock directory before retrying.' >&2
    exit 1
fi
tmp=''
cleanup() {
    if [[ -n $tmp ]]; then rm -f -- "$tmp"; fi
    rmdir -- "$lock"
}
trap cleanup EXIT

if [[ ! -e .env ]]; then
    cp -- .env.example .env
fi

# Let Compose resolve dotenv quoting and exported overrides without expanding
# the full deployment configuration.
environment=$(printf 'services: {}\n' | docker compose --project-directory . -f - config --environment)
env_value() {
    printf '%s\n' "$environment" | awk -v key="$1=" 'index($0, key) == 1 {print substr($0, length(key) + 1); exit}'
}

if [[ -z $(env_value LLM_API_KEY) && $(env_value LLM_CALLS_ENABLED) != false ]]; then
    echo 'Set LLM_API_KEY in .env to your Gemini project key, then rerun bash deploy/up.sh.' >&2
    exit 1
fi

commit=$(git rev-parse HEAD)
replacements=()
keys=''
for name in ADMIN_TOKEN CURATION_WORKER_TOKEN; do
    if [[ -n $(env_value "$name") ]]; then continue; fi
    keys+="$name "
    replacements+=("$name=$(od -An -v -tx1 -N32 /dev/urandom | tr -d '[:space:]')")
done

if [[ $(env_value APP_COMMIT) != "$commit" ]]; then
    keys+='APP_COMMIT '
    replacements+=("APP_COMMIT=$commit")
fi

if (( ${#replacements[@]} )); then
    tmp=$(mktemp .env.bootstrap.XXXXXX)
    awk -v replaced="$keys" '
        BEGIN { count = split(replaced, keys, " "); for (i = 1; i <= count; i++) skip[keys[i]] = 1 }
        {
            assignment = $0
            sub(/^[[:space:]]*(export[[:space:]]+)?/, "", assignment)
            sub(/[[:space:]]*=.*/, "", assignment)
            if (!(assignment in skip)) print
        }
    ' .env > "$tmp"
    printf '\n' >> "$tmp"
    printf '%s\n' "${replacements[@]}" >> "$tmp"
    mv -f -- "$tmp" .env
    tmp=''
fi
export APP_COMMIT="$commit"

compose config --quiet
compose build app
compose up --no-build --wait --wait-timeout 600 --remove-orphans
echo 'The chatbot and Knowledge Studio worker are ready. The dashboard token is in .env or your environment.'
