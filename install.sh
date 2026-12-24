#!/bin/sh
# Put bench-stream's scripts, units, udev rules and NetworkManager profiles where the bench runs them.
#
#   ./install.sh               user part: scripts -> ~/.local/bin, units -> ~/.config/systemd/user,
#                              KDE scene shortcuts and the KWin focus script -> ~/.local/share,
#                              PipeWire client drop-ins -> ~/.config/pipewire/client.conf.d
#   sudo ./install.sh --system system part: pixy-* -> /usr/local/bin, rules -> /etc/udev/rules.d,
#                              NetworkManager profiles -> /usr/lib/NetworkManager/system-connections
#   ./install.sh --diff        show what differs between this checkout and what's installed
#
# It copies files and reloads systemd / udev / NetworkManager / KDE's app list.
# It never enables, starts or restarts a service, KWin script or network link:
# do that yourself once you've looked at the change.
set -eu

HERE=$(cd "$(dirname "$0")" && pwd)
USER_SCRIPTS="obsctl obs-golive obs-micwatch obs-sceneswitch mevo-relay mevo-watch obs-launch"
SYSTEM_SCRIPTS="pixy-tune pixy-track"
BIN="$HOME/.local/bin"
UNITS="$HOME/.config/systemd/user"
APPS="$HOME/.local/share/applications"
KWIN="$HOME/.local/share/kwin/scripts"
PWCONF="$HOME/.config/pipewire/client.conf.d"
SBIN=/usr/local/bin
RULES=/etc/udev/rules.d
# Not /etc/NetworkManager/system-connections: on Ubuntu, every network-manager
# upgrade moves keyfiles from there into /etc/netplan and deletes them.
NMCONN=/usr/lib/NetworkManager/system-connections

pairs() {  # "source target" per line, for the part asked for
    case "$1" in
    user)
        for s in $USER_SCRIPTS; do echo "$HERE/bin/$s $BIN/$s"; done
        for u in "$HERE"/systemd/user/*.service; do echo "$u $UNITS/$(basename "$u")"; done
        for a in "$HERE"/kde/applications/*.desktop; do echo "$a $APPS/$(basename "$a")"; done
        for c in "$HERE"/pipewire/client.conf.d/*.conf; do echo "$c $PWCONF/$(basename "$c")"; done
        (cd "$HERE/kde/kwin" && find . -type f | sort) | while read -r f; do
            echo "$HERE/kde/kwin/${f#./} $KWIN/${f#./}"
        done
        ;;
    system)
        for s in $SYSTEM_SCRIPTS; do echo "$HERE/bin/$s $SBIN/$s"; done
        for r in "$HERE"/udev/*.rules; do echo "$r $RULES/$(basename "$r")"; done
        for n in "$HERE"/networkmanager/system-connections/*.nmconnection; do echo "$n $NMCONN/$(basename "$n")"; done
        ;;
    esac
}

kf() {  # kf FILE SECTION KEY: one value from a keyfile, read from its own section only
    sed -n "/^\[$2\]/,/^\[/s/^$3=//p" "$1"
}

nm_others() (  # "uuid name" of any other NetworkManager profile bound to keyfile $1's link
    uuid=$(kf "$1" connection uuid)
    mac=$(kf "$1" ethernet mac-address | tr 'A-F' 'a-f')
    [ -n "$mac" ] || exit 0
    ifname="enx$(echo "$mac" | tr -d :)"  # systemd names a USB NIC after its MAC
    nmcli -t -f UUID,TYPE connection show | while IFS=: read -r u t; do
        case "$t" in 802-3-ethernet | ethernet) ;; *) continue ;; esac
        [ "$u" != "$uuid" ] || continue
        bound=$(nmcli -g connection.interface-name,802-3-ethernet.mac-address connection show "$u" |
            tr -d '\\' | tr 'A-F' 'a-f' | tr '\n' ' ')
        case " $bound " in
        *" $ifname "* | *" $mac "*) echo "$u $(nmcli -g connection.id connection show "$u")" ;;
        esac
    done
)

case "${1:-}" in
--diff)
    # As yourself: under sudo, $HOME is root's and every user file looks missing.
    [ "$(id -u)" -ne 0 ] || { echo "run --diff as yourself, not root" >&2; exit 1; }
    { pairs user; pairs system; } | while read -r src dst; do
        if [ ! -e "$dst" ]; then
            echo "not installed: $dst"
        elif [ ! -r "$dst" ]; then
            # The NetworkManager profile is root-only. Compare through sudo if it
            # needs no password, else say how.
            if sudo -n true 2>/dev/null; then
                if ! sudo -n cmp -s "$src" "$dst"; then
                    echo "differs:       $dst"
                    sudo -n diff -u "$dst" "$src" || true
                fi
            else
                echo "root only:     $dst (compare with: sudo diff -u '$dst' '$src')"
            fi
        elif ! cmp -s "$src" "$dst"; then
            echo "differs:       $dst"
            diff -u "$dst" "$src" || true
        elif [ -x "$src" ] && [ ! -x "$dst" ]; then
            echo "not executable: $dst"
        fi
    done
    ;;
--system)
    [ "$(id -u)" -eq 0 ] || { echo "install.sh --system needs root (sudo)" >&2; exit 1; }
    pairs system | while read -r src dst; do
        case "$dst" in *.rules) mode=0644 ;; *.nmconnection) mode=0600 ;; *) mode=0755 ;; esac
        install -D -T -m "$mode" "$src" "$dst" || exit 1
        echo "installed $dst"
    done
    udevadm control --reload
    echo "udev rules reloaded. They apply the next time each device appears (replug or reboot)."
    if command -v nmcli >/dev/null 2>&1; then
        if nmcli connection reload; then
            echo "NetworkManager profiles reloaded. A link changes over the next time it comes up."
            for n in "$HERE"/networkmanager/system-connections/*.nmconnection; do
                id=$(kf "$n" connection id)
                uuid=$(kf "$n" connection uuid)
                # reload succeeds even when NetworkManager skipped the file, so ask
                # where the profile came from.
                from=$(nmcli -t -f UUID,FILENAME connection show | sed -n "s/^$uuid://p")
                if [ -z "$from" ]; then
                    echo "NetworkManager didn't load $id. Look in: journalctl -u NetworkManager." >&2
                    echo "  A profile deleted with nmcli leaves /etc/NetworkManager/system-connections/$uuid.nmmeta: remove it and reload (see README)." >&2
                    continue
                elif [ "$from" != "$NMCONN/$(basename "$n")" ]; then
                    echo "$id is loaded from $from, which hides the installed one." >&2
                    echo "  An nmcli-modified copy does that: see README for removing it." >&2
                    continue
                fi
                echo "  To change over now: nmcli connection up $id"
                nm_others "$n" | while read -r u name; do
                    echo "  '$name' ($u) is bound to the same link. $id wins when the link comes up"
                    echo "  (higher autoconnect-priority). Once $id is up, remove the old one: nmcli connection delete $u"
                done
            done
        else
            echo "NetworkManager didn't reload. Run: nmcli connection reload" >&2
        fi
    fi
    ;;
"")
    [ "$(id -u)" -ne 0 ] || { echo "run the user part as yourself, not root" >&2; exit 1; }
    pairs user | while read -r src dst; do
        case "$dst" in "$BIN"/*) mode=0755 ;; *) mode=0644 ;; esac
        install -D -T -m "$mode" "$src" "$dst" || exit 1
        echo "installed $dst"
    done
    systemctl --user daemon-reload
    echo "systemd reloaded. Restart a changed service with: systemctl --user restart <name>"
    if command -v kbuildsycoca6 >/dev/null 2>&1; then
        kbuildsycoca6 >/dev/null 2>&1 || true  # picks up new scene shortcuts
        echo "KDE app list rebuilt. A changed KWin script loads when you re-enable it (see README)."
    fi
    ;;
*)
    sed -n '2,13p' "$0" | sed 's/^# \{0,1\}//'
    exit 2
    ;;
esac
