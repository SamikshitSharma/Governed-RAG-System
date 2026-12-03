#!/bin/sh
set -eu
: "${RAG_STATE_UUID:?Set the assigned data disk filesystem UUID}"
[ "${RAG_STATE_DIR:?}" = /srv/governed-state/live ]
[ "$(findmnt -rn -M /srv/governed-state -o UUID)" = "$RAG_STATE_UUID" ]
case "$(findmnt -rn -M /srv/governed-state -o FSTYPE)" in
    ext4|xfs) ;;
    *) exit 1 ;;
esac
for file in release-state.json catalog-v1.sqlite provider-ledger.sqlite research-summary.json; do
    test -f "$RAG_STATE_DIR/$file" && test ! -L "$RAG_STATE_DIR/$file" || exit 1
done
check_image() {
    [ "$(docker image inspect --format '{{.Id}}' "$1")" = "$2" ]
}
check_image "${RAG_API_IMAGE:?}" "${RAG_API_ID:?}"
check_image "${RAG_UI_IMAGE:?}" "${RAG_UI_ID:?}"
check_image "${RAG_EDGE_IMAGE:?}" "${RAG_EDGE_ID:?}"
