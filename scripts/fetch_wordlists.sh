#!/bin/sh
# Download the wordlists that drive `shopscan discover`.
#
# The frequency-ordered list is the primary source.  Bare-word handles are
# the highest-yield discovery vector we measured (~29% of probes land on a
# live storefront), and common words hit far more often than rare ones, so
# the list is probed in frequency order -- reaching a target store count
# with far fewer requests.
#
# Both files are ignored by git (see .gitignore); this script restores them.
set -e
cd "$(dirname "$0")/.."
mkdir -p data

FREQ_URL="https://norvig.com/ngrams/count_1w.txt"
ALPHA_URL="https://raw.githubusercontent.com/dwyl/english-words/master/words_alpha.txt"

if [ ! -s data/freq_words.txt ]; then
  echo "[words] downloading frequency-ordered list..."
  curl -fsSL --retry 3 "$FREQ_URL" -o data/freq_words.txt ||
    echo "[words] WARN frequency list unavailable, falling back to the full wordlist"
fi

if [ ! -s data/words_alpha.txt ]; then
  echo "[words] downloading full wordlist fallback..."
  curl -fsSL --retry 3 "$ALPHA_URL" -o data/words_alpha.txt ||
    echo "[words] WARN fallback wordlist unavailable"
fi

wc -l data/freq_words.txt data/words_alpha.txt 2>/dev/null || true
