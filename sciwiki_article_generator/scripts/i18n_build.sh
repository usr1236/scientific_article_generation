#!/usr/bin/env bash
# ----------------------------------------------------------------------
# Translation catalogue management for i18n template mode.
#
#   ./scripts/i18n_build.sh extract   - scan templates -> messages.pot
#   ./scripts/i18n_build.sh init <lang> - create new empty catalogue
#   ./scripts/i18n_build.sh update    - merge new strings into existing .po
#   ./scripts/i18n_build.sh compile   - .po -> .mo (Jinja loads the .mo)
# ----------------------------------------------------------------------
set -e
cd "$(dirname "$0")/.."

CMD=${1:-compile}

case "$CMD" in
  extract)
    pybabel extract -F babel.cfg -o locales/messages.pot templates/i18n/
    echo "wrote locales/messages.pot"
    ;;
  init)
    LANG=${2:?usage: i18n_build.sh init <lang>}
    pybabel init -i locales/messages.pot -d locales -l "$LANG"
    ;;
  update)
    pybabel update -i locales/messages.pot -d locales
    ;;
  compile)
    for d in locales/*/LC_MESSAGES/messages.po; do
      lang=$(echo "$d" | cut -d/ -f2)
      pybabel compile -d locales -l "$lang"
    done
    ;;
  *)
    echo "Unknown command: $CMD"; exit 1;;
esac
