#!/.refract-bootstrap/rootful/bootstrap-sh
# System-resident signed mksh and guard run before package initialization.
set -eu
BASE=/.refract-bootstrap/rootful
/usr/libexec/refract-rootful-runtime remount --binding "$BASE/binding.json" --package "$BASE/package.identity"
exec /bin/sh -e "$BASE/firstboot.sh"
