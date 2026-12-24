#!/usr/bin/env bash
# Live check: `docker stop` during a large startup scan, then count the jobs in the queue file.
#
# Mounts this checkout's subgen.py, language_code.py and launcher.py over a subgen image, so
# one image can test any branch. Build a CPU image once from the repository root:
#     docker build -f Dockerfile.whispercpp -t subgen-local .
# Then, from the repository root:
#     IMAGE=subgen-local tests/manual/stop_check.sh
#
# Settings (environment): IMAGE (required), FILES (default 2000), DELAY seconds after the scan
# starts before stopping (default 3), WORK folder (default ./.stop-check), PORT (default 9000),
# LAUNCHER (default ./launcher.py). Before McCloudS/subgen#454 is merged, point LAUNCHER at that
# PR's launcher.py; with the old launcher, `docker stop` never reaches subgen and exits 137.
# Needs docker and ffmpeg. The first run downloads the `tiny` model into $WORK/models.
set -euo pipefail
: "${IMAGE:?set IMAGE to a subgen image, see the header of this script}"
FILES=${FILES:-2000} DELAY=${DELAY:-3} WORK=${WORK:-$PWD/.stop-check} PORT=${PORT:-9000} LAUNCHER=${LAUNCHER:-$PWD/launcher.py}
NAME=subgen-stop-check

mkdir -p "$WORK/models" "$WORK/media"
if [ "$(find "$WORK/media" -name '*.mkv' | wc -l)" -ne "$FILES" ]; then
  rm -f "$WORK"/media/*.mkv
  ffmpeg -loglevel error -f lavfi -i "sine=frequency=660:duration=5" -c:a pcm_s16le "$WORK/media/clip0.mkv"
  for i in $(seq 1 $((FILES - 1))); do cp "$WORK/media/clip0.mkv" "$WORK/media/clip$i.mkv"; done
fi
rm -rf "$WORK/state"; mkdir -p "$WORK/state"  # fresh queue file and probe cache every run

docker rm -f "$NAME" >/dev/null 2>&1 || true
docker run -d --name "$NAME" -p "127.0.0.1:$PORT:9000" \
  -v "$PWD/subgen.py:/subgen/subgen.py:ro" -v "$PWD/language_code.py:/subgen/language_code.py:ro" \
  -v "$LAUNCHER:/subgen/launcher.py:ro" \
  -v "$WORK/media:/media" -v "$WORK/models:/cache/models" -v "$WORK/state:/state" \
  -e UPDATE=False -e BRANCH=main -e TRANSCRIBE_FOLDERS=/media -e WHISPER_MODEL=tiny \
  -e TRANSCRIBE_DEVICE=cpu -e CONCURRENT_TRANSCRIPTIONS=1 -e PROBE_WORKERS=2 \
  -e QUEUE_FILE=/state/subgen_queue.json -e PROBE_CACHE_PATH=/state/probe_cache.db \
  -e PUID="$(id -u)" -e PGID="$(id -g)" "$IMAGE" >/dev/null

end=$((SECONDS + 300))
until docker logs "$NAME" 2>&1 | grep -q "Starting to search folders"; do
  [ $SECONDS -lt $end ] || { echo "the scan didn't start within 300 s"; docker logs "$NAME" 2>&1 | tail -20; exit 1; }
  sleep 1
done
sleep "$DELAY"

start=$(date +%s.%N)
docker stop "$NAME" >/dev/null
echo "docker stop took $(awk -v s="$start" -v e="$(date +%s.%N)" 'BEGIN { printf "%.2f", e - s }') s, $DELAY s into a $FILES-file scan"
echo "exit code: $(docker inspect -f '{{.State.ExitCode}}' "$NAME") (0 = clean stop, 137 = killed after the timeout)"
logs=$(docker logs "$NAME" 2>&1)
echo "\"Application shutdown complete\" logged: $(echo "$logs" | grep -c 'Application shutdown complete'), tracebacks: $(echo "$logs" | grep -c Traceback)"
if [ -f "$WORK/state/subgen_queue.json" ]; then
  echo "jobs in the queue file: $(python3 -c 'import json,sys; print(len(json.load(open(sys.argv[1]))))' "$WORK/state/subgen_queue.json")"
else
  echo "no queue file was written"
fi
docker rm "$NAME" >/dev/null
