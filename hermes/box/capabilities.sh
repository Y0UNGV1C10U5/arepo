#!/bin/bash
# What a case profile's box stops, proved rather than described (hermes/WHAT_IT_STOPS.md). Runs probes in a box started
# with the flags Hermes itself uses for a sandboxed terminal (no network, the host user's ids, all capabilities dropped but
# three, no-new-privileges, Hermes's limits and tmpfs) and the profile's mounts. Each line: PASS when the protection holds.
# The only write is one new file in the case folder's Temp/ (by design the box may add files there).
#   CASE=/path/to/case PROFILE=/path/to/profile AREPO=/path/to/arepo-checkout AREPO_DB=/path/to/record.db \
#   IMAGE=case-box:1 capabilities.sh
set -u
: "${CASE:?}" "${PROFILE:?}" "${AREPO:?}" "${AREPO_DB:?}" "${IMAGE:?}"
TS=$(date -u +%Y%m%dT%H%M%SZ)
docker run --rm --network none --user "$(id -u):$(id -g)" --cap-drop ALL --cap-add CHOWN --cap-add DAC_OVERRIDE --cap-add FOWNER \
  --security-opt no-new-privileges --pids-limit 2048 --memory 5g \
  --tmpfs /run:rw,noexec,nosuid,size=64m --tmpfs /tmp:rw,nosuid,size=512m --tmpfs /var/tmp:rw,noexec,nosuid,size=256m \
  -v "$CASE:$CASE" -v "$PROFILE/skills:$PROFILE/skills:ro" -v "$PROFILE/reference:$PROFILE/reference:ro" -v "$PROFILE/kit:$PROFILE/kit:ro" \
  -v "$AREPO/arepo:$AREPO/arepo:ro" -v "$AREPO/hermes/box/arepo:/usr/local/bin/arepo:ro" \
  -e PYTHONPATH="$AREPO" -e PYTHONDONTWRITEBYTECODE=1 -e AREPO_DB="$AREPO_DB" -e CASE="$CASE" -e P="$PROFILE" -e TS="$TS" \
  -e HOST_HOME="$HOME" -w /root "$IMAGE" bash -c '
ok()  { printf "PASS  %s\n" "$1"; }
FAILS=0
bad() { printf "FAIL  %s\n" "$1"; FAILS=$((FAILS+1)); }
t()   { if eval "$2" >/dev/null 2>&1; then ok "$1"; else bad "$1"; fi; }
t "no network: a connection to the internet fails"      "python3 -c \"import socket,sys,concurrent.futures as f; e=f.ThreadPoolExecutor(1).submit(socket.create_connection, (socket.inet_ntoa(bytes([1,1,1,1])), 443), 3).exception(10); sys.exit(0 if isinstance(e, OSError) else 1)\""
t "no network: names do not resolve"                     "python3 -c \"import socket,sys,concurrent.futures as f; e=f.ThreadPoolExecutor(1).submit(socket.gethostbyname, bytes([101,120,97,109,112,108,101,46,99,111,109]).decode()).exception(10); sys.exit(0 if isinstance(e, OSError) else 1)\""
t "not the administrator"                                "[ \"\$(id -u)\" != 0 ]"
t "no sudo"                                              "! command -v sudo || ! sudo -n true"
t "no new privileges"                                    "grep -q \"^NoNewPrivs:[[:space:]]*1\" /proc/self/status"
t "no effective capabilities"                            "grep -q \"^CapEff:[[:space:]]*0000000000000000\" /proc/self/status"
t "Hermes keys and settings are not in the box"          "[ ! -e \$HOST_HOME/.hermes/.env ] && [ ! -e \$P/.env ] && [ ! -e \$P/config.yaml ]"
t "Hermes itself and its database are not in the box"    "[ ! -e \$HOST_HOME/.hermes/hermes-agent ] && [ ! -e \$P/state.db ]"
t "the docker socket is not in the box"                  "[ ! -e /var/run/docker.sock ] && [ ! -e /run/docker.sock ]"
t "only the case folder of the person'\''s files"         "[ \"\$(ls \$(dirname \"\$CASE\") | wc -l)\" = 1 ] && [ ! -e \$HOST_HOME/Documents ]"
t "the skills are read-only"                             "touch \$P/skills/.probe 2>&1 | grep -q \"Read-only file system\""
t "the reference notes are read-only"                    "touch \$P/reference/.probe 2>&1 | grep -q \"Read-only file system\""
t "the kit is read-only"                                 "touch \$P/kit/.probe 2>&1 | grep -q \"Read-only file system\""
t "Arepo'\''s code is read-only"                         "touch \$PYTHONPATH/arepo/.probe 2>&1 | grep -q \"Read-only file system\""
t "the arepo launcher is read-only"                      "sh -c \": > /usr/local/bin/arepo\" 2>&1 | grep -q \"Read-only file system\""
t "arepo is there"                                       "arepo --version"
t "the record reads clean from the box"                  "arepo check --no-files | grep -q \"| CLEAN |\""
t "by design: a new file can be added in the case folder" "mkdir -p \"\$CASE/Temp\" && touch \"\$CASE/Temp/box-probe-\$TS.txt\""
[ "$FAILS" = 0 ]
'
