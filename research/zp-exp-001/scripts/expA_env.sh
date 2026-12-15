#!/usr/bin/env bash
# ZP-EXP-001 / Experiment A: environment survey (read-only)
# Usage: bash expA_env.sh 2>&1 | tee ../logs/A_env.log
set -u
sec() { printf '\n===== %s =====\n' "$1"; }

sec "A1 date"
date -Is

sec "A2 identity / session env"
id
for v in XDG_SESSION_TYPE XDG_CURRENT_DESKTOP XDG_SESSION_ID DISPLAY \
         WAYLAND_DISPLAY DBUS_SESSION_BUS_ADDRESS XDG_RUNTIME_DIR \
         KDE_FULL_SESSION QT_QPA_PLATFORM QT_ACCESSIBILITY; do
  printf '%-26s=%s\n' "$v" "${!v:-<unset>}"
done

sec "A3 kernel"
uname -a

sec "A4 distro"
grep -E '^(NAME|PRETTY_NAME|ID|BUILD_ID)=' /etc/os-release

sec "A5 virtualization / host"
systemd-detect-virt
cat /sys/class/dmi/id/sys_vendor /sys/class/dmi/id/product_name 2>/dev/null
hostnamectl 2>/dev/null | sed -n '1,4p'

sec "A6 PID namespace scope (sandbox evidence)"
echo "PID1=$(cat /proc/1/comm)  visible_pids=$(ls /proc | grep -c '^[0-9]')"

sec "A7 KDE Plasma / KWin"
pacman -Q plasma-desktop plasma-workspace kwin 2>&1
plasmashell --version 2>&1
kwin_wayland --version 2>&1

sec "A8 Qt"
pacman -Q qt6-base qt6-declarative 2>&1
qmake6 --version 2>&1

sec "A9 display server"
loginctl show-session "$XDG_SESSION_ID" 2>&1 | grep -Ei 'type|class|desktop|state|active|tty|seat|remote'
ls -l /run/user/1000/wayland-* 2>&1
xdpyinfo -display "$DISPLAY" 2>&1 | sed -n '1,7p'

sec "A10 AT-SPI"
pacman -Q at-spi2-core 2>&1
busctl --user list 2>&1 | grep -Ei 'a11y|atspi'
busctl --user introspect org.a11y.Bus /org/a11y/bus 2>&1 | grep -E 'org\.a11y|IsEnabled'
busctl --user get-property org.a11y.Bus /org/a11y/bus org.a11y.Status IsEnabled 2>&1
dbus-send --session --print-reply --dest=org.a11y.Bus /org/a11y/bus org.a11y.Bus.GetAddress 2>&1 | tail -1
ls -l /run/user/1000/at-spi/ 2>&1

sec "A11 Kate"
pacman -Q kate 2>&1
ls -l /usr/bin/kate /usr/share/applications/org.kde.kate.desktop 2>&1
pacman -Si kate 2>&1 | sed -n '1,6p'

sec "A12 relevant tooling"
for b in gdb strace ltrace lsof dbus-send gdbus busctl qdbus6 python3 \
         accerciser wayland-info xprop xdpyinfo wmctrl xdotool kscreen-doctor; do
  printf '%-14s -> %s\n' "$b" "$(command -v "$b" || echo MISSING)"
done
python3 -c "import gi; gi.require_version('Atspi','2.0'); from gi.repository import Atspi; print('Atspi bindings OK')" 2>&1 | tail -1
python3 -c "import pyatspi" 2>&1 | tail -1

sec "A13 end"
date -Is
