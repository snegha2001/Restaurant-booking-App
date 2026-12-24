#!/bin/bash
# Local AI Platform launcher: Ollama, MySQL (optional), 3 restaurants, aggregator, backend, frontend.
#   ./start.sh                 MySQL via Docker (default)
#   DB_MODE=sqlite ./start.sh  no Docker needed
#   SKIP_PIP=1 ./start.sh      skip the package check (faster start)

cd "$(dirname "$0")"
echo "Starting Local AI Platform..."

# Activate Python environment
source venv/bin/activate

R="app/restaurants"
LOG_DIR="$PWD/logs"
mkdir -p "$LOG_DIR"
PIDS=()
DB_MODE="${DB_MODE:-mysql}"
export OLLAMA_MODEL="${OLLAMA_MODEL:-qwen2.5:7b}"

ok()   { echo "  ok  $1"; }
warn() { echo "  !!  $1"; }

# ---------------------------------------------------------------
# Python packages (quiet; the pip "new release" notice is silenced)
# ---------------------------------------------------------------
if [ -z "$SKIP_PIP" ]; then
    echo "Checking Python packages..."
    for d in restaurant_a restaurant_b restaurant_c aggregator; do
        pip install -q --disable-pip-version-check -r "$R/$d/requirements.txt" || warn "pip install failed for $d"
    done
fi

# ---------------------------------------------------------------
# Databases
# ---------------------------------------------------------------
if [ "$DB_MODE" = "mysql" ]; then
    if command -v docker >/dev/null 2>&1 && [ -f "$R/docker-compose.yml" ]; then
        echo "Starting MySQL (Docker)..."
        docker compose -f "$R/docker-compose.yml" up -d
        until docker exec restaurant-mysql mysqladmin ping -h 127.0.0.1 -prootpass --silent >/dev/null 2>&1; do
            sleep 2
        done
        ok "mysql"
        export A_DATABASE_URL="mysql+pymysql://root:rootpass@127.0.0.1:3306/restaurant_a_db"
        export B_DATABASE_URL="mysql+pymysql://root:rootpass@127.0.0.1:3306/restaurant_b_db"
        export AGG_DATABASE_URL="mysql+pymysql://root:rootpass@127.0.0.1:3306/aggregator_db"
    else
        warn "Docker or $R/docker-compose.yml not found, using SQLite"
        DB_MODE="sqlite"
    fi
fi
if [ "$DB_MODE" = "sqlite" ]; then
    export A_DATABASE_URL="sqlite:///$PWD/$R/restaurant_a/restaurant_a.db"
    export B_DATABASE_URL="sqlite:///$PWD/$R/restaurant_b/restaurant_b.db"
    export AGG_DATABASE_URL="sqlite:///$PWD/$R/aggregator/aggregator.db"
fi
export C_DATABASE_URL="sqlite:///$PWD/$R/restaurant_c/restaurant_c.db"   # the demo restaurant always uses SQLite

# ---------------------------------------------------------------
# Ollama
# ---------------------------------------------------------------
if ! curl -s http://localhost:11434/api/tags > /dev/null; then
    ollama serve > "$LOG_DIR/ollama.log" 2>&1 &
    echo "Starting Ollama..."
fi
for _ in $(seq 1 60); do
    curl -s http://localhost:11434/api/tags > /dev/null && break
    sleep 1
done
if curl -s http://localhost:11434/api/tags > /dev/null; then
    ok "ollama"
    ollama list 2>/dev/null | grep -q "${OLLAMA_MODEL%%:*}" || warn "model $OLLAMA_MODEL not found. Run: ollama pull $OLLAMA_MODEL"
else
    warn "ollama did not start (see $LOG_DIR/ollama.log)"
fi

# ---------------------------------------------------------------
# start <name> <folder> <module:app> <port> <health-check path>
# Starts uvicorn, then waits until the health-check URL answers 200.
# (The health path must EXIST: a 404 counts as "not started".)
# ---------------------------------------------------------------
start() {
    local name=$1 dir=$2 app=$3 port=$4 path=$5
    if lsof -iTCP:"$port" -sTCP:LISTEN >/dev/null 2>&1; then
        warn "$name: port $port is already in use (an old copy still running?). Not starting a second one."
        return 1
    fi
    ( cd "$dir" && exec python -m uvicorn "$app" --port "$port" --reload > "$LOG_DIR/$name.log" 2>&1 ) &
    PIDS+=($!)
    for _ in $(seq 1 40); do
        if curl -s -f -o /dev/null "http://127.0.0.1:$port$path"; then
            ok "$name (port $port)"
            return 0
        fi
        sleep 1
    done
    warn "$name did not start:"
    tail -n 8 "$LOG_DIR/$name.log" | sed 's/^/        /'
    return 1
}

# ---------------------------------------------------------------
# Restaurants + aggregator
# ---------------------------------------------------------------
start restaurant_a "$R/restaurant_a" main:app 8001 /openapi.json
start restaurant_b "$R/restaurant_b" main:app 8002 /openapi.json
start restaurant_c "$R/restaurant_c" main:app 8003 /openapi.json

# Register A and B in the aggregator registry once per version. v2 = adds the 'cancel' operation.
# (Re-running resets the A/B rows to the shipped mappings, so it is NOT done on every start.
#  Delete the marker file to force it again.)
SEED_MARK="$R/aggregator/.registry_seeded_v2"
if [ ! -f "$SEED_MARK" ]; then
    ( cd "$R/aggregator" && python seed_registry.py ) && touch "$SEED_MARK"
fi
start aggregator "$R/aggregator" app:app 8010 /health

# ---------------------------------------------------------------
# Main backend + frontend
# ---------------------------------------------------------------
python -m uvicorn app.main:app --reload --reload-exclude "app/restaurants/*" > "$LOG_DIR/backend.log" 2>&1 &
BACKEND_PID=$!

cd frontend
npm run dev > "$LOG_DIR/frontend.log" 2>&1 &
FRONTEND_PID=$!
cd ..

echo "--------------------------------"
echo "Local AI Platform Started!"
echo "Frontend      : http://localhost:3000"
echo "Backend       : http://localhost:8000"
echo "API Docs      : http://localhost:8000/docs"
echo "--------------------------------"
echo "Restaurant A  : http://localhost:8001/docs"
echo "Restaurant B  : http://localhost:8002/docs"
echo "Restaurant C  : http://localhost:8003/docs   (JSON-RPC endpoint: /rpc)"
echo "Aggregator    : http://localhost:8010          (chat)"
echo "Restaurants   : http://localhost:8010/restaurants"
echo "Admin         : http://localhost:8010/admin"
echo "Logs          : $LOG_DIR"
echo "--------------------------------"

# Ctrl+C stops everything started here (MySQL in Docker keeps running)
cleanup() {
    echo; echo "Stopping..."
    for pid in "${PIDS[@]}" "$BACKEND_PID" "$FRONTEND_PID"; do
        [ -n "$pid" ] && { pkill -P "$pid" 2>/dev/null; kill "$pid" 2>/dev/null; }
    done
    exit 0
}
trap cleanup INT TERM

wait
