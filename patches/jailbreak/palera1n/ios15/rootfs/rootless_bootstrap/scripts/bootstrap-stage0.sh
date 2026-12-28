#!/.refract-bootstrap/rootless/bootstrap-sh
# Evaluated by the binpack mksh on System15. Output goes to /dev/console (serial).
# On first boot there is nothing on PATH yet and this mksh has no builtin printf: use echo.
set -u
BASE=/.refract-bootstrap/rootless
STAGE=$BASE/stage
IFS= read -r EXPECTED_ROOT < "$BASE/expected-root"
IFS= read -r PACKAGE_ID < "$BASE/package.identity"
PARENT=${EXPECTED_ROOT%/procursus}
PENDING=$PARENT.pending
STATE=$EXPECTED_ROOT/.refract
# With a passcode, Data stays locked until the first unlock: nothing there can be created or run yet.
# Leave quietly; launchd starts this again (KeepAlive, 15 s).
PROBE=$STATE
[ -d "$PROBE" ] || PROBE=/private/var
( : > "$PROBE/.unlocked" ) 2>/dev/null || exit 1
"$STAGE/rm" -f "$PROBE/.unlocked"
echo "refract rootless: stage0 start $PACKAGE_ID"

STAGED_ID=
[ -f "$STATE/staged-package" ] && IFS= read -r STAGED_ID < "$STATE/staged-package"
if [ -f "$STATE/configured" ]; then
    # Already set up: replace only refract's own files, leave dpkg content and user packages alone.
    if [ "$STAGED_ID" != "$PACKAGE_ID" ]; then
        echo 'refract rootless: updating refract files'
        "$STAGE/tar" -xpf "$BASE/bootstrap.payload.tar" -C "$EXPECTED_ROOT" -T "$BASE/refract-files" \
            && "$STAGE/tar" -xpf "$BASE/bootstrap.support.tar" -C "$EXPECTED_ROOT/usr/libexec/refract-binpack" \
            && echo "$PACKAGE_ID" > "$STATE/staged-package" \
            || echo 'refract rootless: update failed (continuing)'
    fi
elif [ ! -d "$EXPECTED_ROOT/Applications/Sileo.app" ] && [ "$STAGED_ID" != "$PACKAGE_ID" ]; then
    echo 'refract rootless: extracting bootstrap'
    "$STAGE/rm" -rf "$PENDING" "$PARENT"
    "$STAGE/mkdir" -p "$PENDING/procursus/usr/libexec/refract-binpack" "$PENDING/procursus/.refract" || exit 1
    "$STAGE/tar" -xpf "$BASE/bootstrap.payload.tar" -C "$PENDING/procursus" || exit 1
    "$STAGE/tar" -xpf "$BASE/bootstrap.support.tar" -C "$PENDING/procursus/usr/libexec/refract-binpack" || exit 1
    echo "$PACKAGE_ID" > "$PENDING/procursus/.refract/staged-package"
    "$STAGE/mv" "$PENDING" "$PARENT" || exit 1
fi

"$STAGE/rm" -f /private/var/jb
"$STAGE/ln" -s "$EXPECTED_ROOT" /private/var/jb
/var/jb/usr/libexec/refract-rootless-runtime verify --binding "$BASE/binding.json" --package "$BASE/package.identity" \
    || echo 'refract rootless: runtime verify failed (continuing)'
exec /var/jb/bin/sh "$BASE/firstboot.sh"
