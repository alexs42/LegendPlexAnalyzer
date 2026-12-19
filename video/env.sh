# Source from the video directory
export VIDEO="$PWD"
export LPA="$HOME/.venvs/legendplex-analyzer/bin/python"
export CHROME="$HOME/.cache/ms-playwright/chromium-1223/chrome-linux64/chrome"
export PATH=/usr/local/bin:/usr/bin:/bin
export PYTHONDONTWRITEBYTECODE=1 OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
export TMPDIR="$VIDEO/run/tmp" XDG_CACHE_HOME="$VIDEO/run/cache" MPLCONFIGDIR="$VIDEO/run/cache/mpl"
export XDG_CONFIG_HOME="$VIDEO/run/xdg" PYTHONPATH="$VIDEO/../snap18"
export LEGENDPLEX_ANALYZER_CONFIG="$VIDEO/run/config"
export NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost
mkdir -p run/{tmp,config,cache,data/plates} recordings out work
