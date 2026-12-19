# Run from the video directory. Keep all writes, including caches, inside it.
export VIDEO="$PWD"
export LPA="$HOME/.venvs/legendplex-analyzer/bin/python"
export CHROME="$HOME/.cache/ms-playwright/chromium-1223/chrome-linux64/chrome"
export PATH=/usr/local/bin:/usr/bin:/bin
export PYTHONDONTWRITEBYTECODE=1 OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1
export TMPDIR="$VIDEO/run/v3/tmp" XDG_CACHE_HOME="$VIDEO/run/v3/cache" MPLCONFIGDIR="$VIDEO/run/v3/cache/mpl"
export XDG_CONFIG_HOME="$VIDEO/run/v3/xdg" PYTHONPATH="$VIDEO/../snap21"
export LEGENDPLEX_ANALYZER_CONFIG="$VIDEO/run/v3/config"
export NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost
mkdir -p run/v3/{tmp,config,cache,data/plates} recordings out work/v3
