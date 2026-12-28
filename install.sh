#!/usr/bin/env bash
# install.sh - installs zabbix-backup-ui on the Zabbix server host (run as root from this folder).
#
#   ./install.sh                           install / update (run again after editing the config)
#   ./install.sh --enable-global-scripts   same, and also set EnableGlobalScripts=1 + restart zabbix-server
#   ./install.sh --uninstall               remove everything except the archives and the config file
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "Run as root."; exit 1; }
cd "$(dirname "$0")"

CONF=/etc/zabbix-backup-ui.conf
ZCONF=/etc/zabbix/zabbix_server.conf
LIB=/usr/local/lib/zabbix-backup-ui
SPOOL=/var/lib/zabbix-backup-ui
HELPER=/usr/local/bin/zabbix-backup-ui-request
NAME='Backup Zabbix configuration'

if [ "${1:-}" = "--uninstall" ]; then
    [ -r "$LIB/zbx_backup_api.py" ] && python3 -I "$LIB/zbx_backup_api.py" --delete-script "$NAME" || true
    systemctl disable --now zabbix-backup-ui.path 2>/dev/null || true
    rm -f /etc/systemd/system/zabbix-backup-ui.path /etc/systemd/system/zabbix-backup-ui.service /etc/logrotate.d/zabbix-backup-ui \
          /usr/local/sbin/zabbix-backup-ui "$HELPER"
    rm -rf "$LIB" "$SPOOL"
    systemctl daemon-reload
    echo "Removed. Kept: the archives and $CONF."
    echo "EnableGlobalScripts was not changed: set it back to 0 in $ZCONF if nothing else needs it."
    exit 0
fi

getent group zabbix >/dev/null || { echo "Group 'zabbix' not found: run this on the Zabbix server host."; exit 1; }
[ -r "$ZCONF" ] || { echo "Missing $ZCONF"; exit 1; }
command -v python3 >/dev/null || { echo "python3 is required."; exit 1; }
command -v systemctl >/dev/null || { echo "systemd is required."; exit 1; }

install -m 755 bin/zabbix-backup-ui-request "$HELPER"
install -m 700 sbin/zabbix-backup-ui /usr/local/sbin/zabbix-backup-ui
install -d -m 755 "$LIB"
install -m 700 lib/zbx_backup_api.py "$LIB/zbx_backup_api.py"
# $SPOOL: written by root only (result). $SPOOL/queue: the zabbix user drops its request here.
install -d -m 750 -o root -g zabbix "$SPOOL"
install -d -m 770 -o root -g zabbix "$SPOOL/queue"
rm -f "$SPOOL/request" "$SPOOL/request.tmp" "$SPOOL/result.tmp"   # leftovers of older versions
install -m 644 systemd/zabbix-backup-ui.path systemd/zabbix-backup-ui.service /etc/systemd/system/
if [ -d /etc/logrotate.d ]; then
    printf '/var/log/zabbix-backup-ui.log {\n    monthly\n    rotate 6\n    compress\n    missingok\n    notifempty\n    create 600 root root\n}\n' \
        > /etc/logrotate.d/zabbix-backup-ui
fi
systemctl daemon-reload
systemctl enable zabbix-backup-ui.path >/dev/null 2>&1
systemctl restart zabbix-backup-ui.path

if [ ! -e "$CONF" ]; then
    install -m 600 zabbix-backup-ui.conf.example "$CONF"
    echo "Files installed. Now edit $CONF (API URL and token), then run ./install.sh again."
    exit 0
fi
chown root:root "$CONF"; chmod 600 "$CONF"

if ! grep -qE '^[[:space:]]*EnableGlobalScripts[[:space:]]*=[[:space:]]*1[[:space:]]*$' "$ZCONF"; then
    if [ "${1:-}" = "--enable-global-scripts" ]; then
        cp -p "$ZCONF" "$ZCONF.before-backup-ui"
        if grep -qE '^[[:space:]]*EnableGlobalScripts[[:space:]]*=' "$ZCONF"; then
            sed -i -E 's/^[[:space:]]*EnableGlobalScripts[[:space:]]*=.*/EnableGlobalScripts=1/' "$ZCONF"
        else
            printf '\n# Frontend scripts executed on the server (needed by zabbix-backup-ui)\nEnableGlobalScripts=1\n' >> "$ZCONF"
        fi
        echo "EnableGlobalScripts=1 set (copy: $ZCONF.before-backup-ui). Restarting zabbix-server..."
        systemctl restart zabbix-server; sleep 5
        systemctl is-active --quiet zabbix-server || { echo "zabbix-server did not restart: journalctl -u zabbix-server"; exit 1; }
    else
        echo "WARNING: EnableGlobalScripts=1 is not set in $ZCONF (off by default on new installs since Zabbix 7.0)."
        echo "         Without it the frontend entry fails with 'Global script execution on Zabbix server is disabled'."
        echo "         Set it and restart zabbix-server, or run: ./install.sh --enable-global-scripts"
    fi
fi

python3 -I "$LIB/zbx_backup_api.py" --create-script "$HELPER" "$NAME"
echo
echo "Done. Test it from the command line first:  /usr/local/sbin/zabbix-backup-ui"
echo "Then from the frontend: click the Zabbix server host > Backup > $NAME"
