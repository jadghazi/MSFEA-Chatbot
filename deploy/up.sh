#!/usr/bin/env bash
# First install and updates behind the site's existing reverse proxy.
set -euo pipefail
cd -- "$(dirname -- "$0")/.."
umask 077

compose() { docker compose -f docker-compose.prod.yml "$@"; }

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
# the production model, which deliberately requires its internal secrets.
environment=$(printf 'services: {}\n' | docker compose --project-directory . -f - config --environment)
env_value() {
    printf '%s\n' "$environment" | awk -v key="$1=" 'index($0, key) == 1 {print substr($0, length(key) + 1); exit}'
}

if [[ -z $(env_value LLM_API_KEY) && $(env_value LLM_CALLS_ENABLED) != false ]]; then
    echo 'Set LLM_API_KEY in .env to your Gemini project key, then rerun bash deploy/up.sh.' >&2
    exit 1
fi

project=$(env_value COMPOSE_PROJECT_NAME)
commit=$(git rev-parse HEAD)
replacements=()
keys=''
for name in ADMIN_TOKEN CURATION_WORKER_TOKEN N8N_WEBHOOK_SECRET N8N_DB_PASSWORD N8N_ENCRYPTION_KEY; do
    if [[ -n $(env_value "$name") ]]; then continue; fi
    if [[ $name == N8N_DB_PASSWORD || $name == N8N_ENCRYPTION_KEY ]]; then
        # PostgreSQL won't apply a new password to an initialized volume.
        db_volume=$(docker volume ls -q --filter "label=com.docker.compose.project=$project" \
            --filter label=com.docker.compose.volume=n8n_pgdata)
        if [[ -n $db_volume ]]; then
            echo "Restore $name for the existing n8n database before retrying." >&2
            exit 1
        fi
    fi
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
compose up --build --wait --wait-timeout 600

# The readiness endpoint can turn green before n8n registers its webhooks.
# Inspect the registrations without sending work to the publication workflow.
for ((attempt = 0; attempt < 24; attempt++)); do
    registered=$(compose exec -T n8n-db psql -X -U n8n -d n8n -At -v ON_ERROR_STOP=1 <<'SQL'
SELECT count(DISTINCT "webhookPath") FROM webhook_entity
WHERE method = 'POST' AND "webhookPath" IN ('kb-validation', 'kb-publication');
SQL
    )
    if [[ $registered == 2 ]]; then
        echo 'The chatbot and Knowledge Studio workflow are ready. The dashboard token is in .env or your environment.'
        exit 0
    fi
    sleep 5
done
echo 'Knowledge Studio webhooks did not register. Inspect the n8n service logs.' >&2
exit 1
