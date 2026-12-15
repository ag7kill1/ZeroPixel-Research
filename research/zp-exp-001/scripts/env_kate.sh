# ZP-EXP-001: run Kate from a locally extracted package (no system install, no root)
# Usage: source env_kate.sh   then   kate ...
PREFIX="$HOME/ZeroPixelSandbox/zp-exp-001/opt/kate"
export PATH="$PREFIX/usr/bin:$PATH"
export XDG_DATA_DIRS="$PREFIX/usr/share:/usr/share:/usr/local/share"
export QT_PLUGIN_PATH="$PREFIX/usr/lib/qt6/plugins:/usr/lib/qt6/plugins"
export LD_LIBRARY_PATH="$PREFIX/usr/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
