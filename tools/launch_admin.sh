#!/usr/bin/env bash
# Opens the Office Pantry command center (tools/admin.py) from a desktop icon.
#
# A desktop icon starts with no shell profile, so micromamba and its environments are found
# here by hand, and a failure is shown in a dialog because there is no terminal to read.
# If the command center is already running, this only opens the page again.
#
# The server runs in the background (127.0.0.1 only). Click Exit on the page to stop it;
# as a fallback:  pkill -f tools/admin.py
#
# Desktop entry: see "Desktop icon" in README.md.

PORT=8765
URL="http://127.0.0.1:$PORT/tools/admin/"
ENV_NAME="office-pantry"

here="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)"
repo="$(dirname "$here")"

notify_error() {
    local message="$1"
    echo "$message" >&2
    if command -v kdialog >/dev/null 2>&1; then
        kdialog --title "Office Pantry" --error "$message"
    elif command -v zenity >/dev/null 2>&1; then
        zenity --error --title="Office Pantry" --text="$message" --no-markup
    elif command -v notify-send >/dev/null 2>&1; then
        notify-send "Office Pantry" "$message"
    fi
}

# True when the command center (not some other program) answers on the port.
already_running() {
    local reply
    exec 3<>"/dev/tcp/127.0.0.1/$PORT" 2>/dev/null || return 1
    printf 'GET /tools/admin/ HTTP/1.0\r\nHost: 127.0.0.1:%s\r\n\r\n' "$PORT" >&3
    reply="$(timeout 2 cat <&3 2>/dev/null)"
    exec 3<&- 3>&-
    [[ "$reply" == *"Pantry Command Center"* ]]
}

find_micromamba() {
    if [ -n "${MAMBA_EXE:-}" ] && [ -x "$MAMBA_EXE" ]; then echo "$MAMBA_EXE"; return 0; fi
    if command -v micromamba >/dev/null 2>&1; then command -v micromamba; return 0; fi
    local candidate
    for candidate in "$HOME/.local/bin/micromamba" "$HOME/micromamba/bin/micromamba"; do
        if [ -x "$candidate" ]; then echo "$candidate"; return 0; fi
    done
    return 1
}

# micromamba finds environments under MAMBA_ROOT_PREFIX, which a shell sets from ~/.bashrc but
# an icon does not. When it is unset, use the first candidate that holds the environment.
bashrc_root_prefix() {
    local line value
    [ -r "$HOME/.bashrc" ] || return 1
    line="$(grep -E '^[[:space:]]*(export[[:space:]]+)?MAMBA_ROOT_PREFIX=' "$HOME/.bashrc" | tail -n 1)" || return 1
    [ -n "$line" ] || return 1
    value="${line#*MAMBA_ROOT_PREFIX=}"
    value="${value%%#*}"
    value="$(echo "$value" | sed -e 's/[[:space:]]*$//' -e "s/^[\"']//" -e "s/[\"']\$//")"
    value="${value//\$\{HOME\}/$HOME}"
    value="${value//\$HOME/$HOME}"
    case "$value" in "~"|"~/"*) value="$HOME${value#\~}" ;; esac
    [ -n "$value" ] && echo "$value"
}

resolve_root_prefix() {
    if [ -n "${MAMBA_ROOT_PREFIX:-}" ]; then return 0; fi
    local candidate
    for candidate in "$(bashrc_root_prefix)" "$HOME/micromamba" "$HOME/.local/share/mamba" "$HOME/.micromamba"; do
        if [ -n "$candidate" ] && [ -d "$candidate/envs/$ENV_NAME" ]; then
            export MAMBA_ROOT_PREFIX="$candidate"
            return 0
        fi
    done
    return 0
}

if already_running; then
    xdg-open "$URL" >/dev/null 2>&1 &
    exit 0
fi

mamba="$(find_micromamba)" || {
    notify_error "micromamba was not found, so the command center cannot start. Install micromamba and create the $ENV_NAME environment (environment.yaml)."
    exit 1
}

cd "$repo" || { notify_error "The Office Pantry folder was not found: $repo"; exit 1; }
resolve_root_prefix

log_dir="${XDG_CACHE_HOME:-$HOME/.cache}/office-pantry"
mkdir -p "$log_dir" 2>/dev/null
log="$log_dir/launch.log"
if ! ( umask 077; : > "$log" ) 2>/dev/null; then log="$(mktemp 2>/dev/null || echo /dev/null)"; fi

# Not exec: a failed start has to be told to the user. Signals that reach this script
# (logout) are passed on to the server, and then the exit stays silent.
stopped=""
child=""
forward() {
    stopped=1
    if [ -n "$child" ]; then kill -TERM "$child" 2>/dev/null; fi
}
trap forward TERM INT HUP

"$mamba" run -n "$ENV_NAME" python tools/admin.py --port "$PORT" >>"$log" 2>&1 &
child=$!
status=0
while :; do
    wait "$child"
    status=$?
    kill -0 "$child" 2>/dev/null || break
done
trap - TERM INT HUP

if [ "$status" -ne 0 ] && [ -z "$stopped" ]; then
    tail_text="$(tail -n 12 "$log" 2>/dev/null | cut -c1-300)"
    notify_error "The command center stopped with an error (exit code $status). The last lines it printed:

${tail_text:-(nothing was printed)}

Full text: $log"
fi
exit "$status"
