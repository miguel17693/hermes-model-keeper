#!/bin/sh
# Install files only. User must choose and activate ONE scheduler separately.
set -eu
umask 077
cd "$(dirname "$0")"
lib="$HOME/.local/lib/hermes-model-keeper"
units="$HOME/.config/systemd/user"
name=hermes-model-keeper
case "${1:-install}" in
  install)
    test -f "$HOME/.hermes/hermes-agent/hermes_bootstrap.py"
    test -x "$HOME/.local/bin/hermes"
    /usr/bin/python3 -I -c 'import sys; sys.exit(sys.version_info < (3, 10))'
    install -d -m 700 "$lib"
    install -m 700 keeper.py "$lib/keeper.py.new"
    mv -f "$lib/keeper.py.new" "$lib/keeper.py"
    if command -v systemctl >/dev/null && systemctl --user show-environment >/dev/null 2>&1; then
      mkdir -p "$units"
      for suffix in service timer; do
        install -m 600 "$name.$suffix" "$units/$name.$suffix"
      done
      systemctl --user daemon-reload
    else
      printf '%s\n' 'No systemd user manager: CLI only.'
    fi
    printf '%s\n' 'Core installed. No scheduler was activated. Run a trial before enabling.' ;;
  uninstall)
    if test -f "$units/$name.timer"; then
      systemctl --user disable --now "$name.timer"
      systemctl --user stop "$name.service"
      rm -f "$units/$name.timer" "$units/$name.service"
      systemctl --user daemon-reload
    fi
    rm -f "$lib/keeper.py"
    printf '%s\n' 'Core removed. Status history and native caches retained.' ;;
  *) printf '%s\n' 'Usage: sh core/install.sh [install|uninstall]' >&2; exit 2 ;;
esac
