#!/bin/zsh -f
set -eu
cd -- "${0:A:h}"
export CLARITY_PORT=8765
base="http://127.0.0.1:$CLARITY_PORT"
ready() {
  /usr/bin/curl --noproxy '*' --max-time 1 --fail --silent "$base/api/health" | /usr/bin/grep -q '"app":"clarity-lectures"'
}
if ready; then
  /usr/bin/open "$base/"
  exit 0
fi
if [[ -x Clarity.app/Contents/MacOS/Clarity ]]; then
  exec /usr/bin/open "$PWD/Clarity.app"
fi
print 'Keep this terminal open while using Clarity. Press Control-C to quit.'
(
  for ((attempt=0;attempt<300;attempt++)); do
    if ready; then
      /usr/bin/open "$base/"
      exit 0
    fi
    /bin/sleep .3
  done
) &
exec "$PWD/scripts/run-server"
