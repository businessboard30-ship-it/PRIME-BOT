#!/bin/sh
# Picks the right start command for each Railway service of this repo.
# Optional override: set SERVICE_ROLE=all|bot|api|clone|dashboard on a service.
# all = bot and API together; stop the separate bot service when you use it.

role="$SERVICE_ROLE"
if [ -z "$role" ]; then
  name="$(printf '%s' "$RAILWAY_SERVICE_NAME" | tr '[:upper:]' '[:lower:]')"
  case "$name" in
    *clone*)           role=clone ;;
    *dashboard*)       role=dashboard ;;
    *api*|*web*)       role=api ;;
    *bot*)             role=bot ;;
    *)                 role=api ;;  # fallback: unknown name -> API server
  esac
fi

echo "[start.sh] service='$RAILWAY_SERVICE_NAME' role='$role'"

case "$role" in
  all)
    python -u api_server.py &
    api=$!
    python -u -m discord_bot.bot &
    bot=$!
    trap 'kill $api $bot 2>/dev/null; wait; exit 0' TERM INT
    # if either one stops, stop the other and fail, so Railway restarts both
    while kill -0 $api 2>/dev/null && kill -0 $bot 2>/dev/null; do sleep 5; done
    echo "[start.sh] a process stopped; restarting the service"
    kill $api $bot 2>/dev/null
    wait
    exit 1 ;;
  bot)       exec python -m discord_bot.bot ;;
  clone)     exec python -u -m discord_bot.clone_manager ;;
  dashboard) exec pnpm start ;;
  api|*)     exec python -u api_server.py ;;
esac
