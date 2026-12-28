# zabbix-backup-ui

Back up your Zabbix configuration with one click from the Zabbix frontend.

After installation, the host menu of your Zabbix server (Monitoring → Hosts, maps, problems, widgets) gets a
**Backup → Backup Zabbix configuration** entry. Click it, confirm, and the result is shown in the script output
window, with an optional Telegram notification. It also runs from the command line or from cron.

Each run creates an archive in `/var/backups/zabbix-ui/`: `zabbix-conf-YYYYMMDD-HHMMSS.tar.gz` when run from
the command line or cron, `zabbix-ui-conf-YYYYMMDD-HHMMSS.tar.gz` when requested from the frontend. The two kinds
rotate separately (the last `KEEP`, default 10, of each), so frontend clicks can never push out the scheduled
backups. Each archive contains:

| Folder | Content | Use it to |
|---|---|---|
| `db/` | database dump **without history, trends and audit log data** (their table structure is kept) | restore the whole configuration on the same Zabbix version |
| `files/` | `/etc/zabbix`, alert and external scripts, the web server and PHP-FPM config for Zabbix, sudoers rules that mention zabbix, plus your `EXTRA_PATHS` | put the server files back |
| `export/*.yaml` | templates, hosts, host and template groups, maps, images, media types (`configuration.export`, in batches of `EXPORT_BATCH`: large sets go to `export/<type>/part-NNN.yaml`) | import single objects from the frontend, also into a newer Zabbix |
| `export/*.json` | dashboards, actions, users and user groups (no passwords), roles, global macros, scripts, maintenances, discovery rules, regexps, services, SLAs, settings | keep a readable reference, diff two backups, recreate objects with the API |
| `RESTORE.txt` | restore instructions | |

If one API section fails (for example a method your version does not have), the backup goes on and lists it in
`export/ERRORS.txt`.

## How it works

```
frontend → zabbix-server runs /usr/local/bin/zabbix-backup-ui-request as user "zabbix"
           it only writes a request file to /var/lib/zabbix-backup-ui/queue/ and waits for the result
systemd:   zabbix-backup-ui.path sees the file → zabbix-backup-ui.service (root)
           → /usr/local/sbin/zabbix-backup-ui → archive + result file (+ Telegram)
```

### Security model

- The `zabbix` user gets **no sudo rights** and cannot read the archives (`DEST` is root-only, archives are 600).
- It can write only to `/var/lib/zabbix-backup-ui/queue/`. The root side never reads what is written there: it only
  deletes the request file, so planted symlinks or odd file contents have no effect. The result shown in the
  frontend is written by root to `/var/lib/zabbix-backup-ui/` (root:zabbix 750), where `zabbix` cannot write.
- Requests are rate limited (`MIN_INTERVAL`, default 60 s, failed attempts included) and a lock lets only one
  backup run at a time, whoever started it (frontend, cron, command line).
- A backup is reported as successful only if the database dump, the file copy and the archive check (`gzip -t`)
  all succeeded. It is built in `DEST` and moved in place only at the end.
- The frontend entry is limited to one host group and one user group (`ZBX_USERGROUP`, plus Super admins).
  If the user group does not exist the installer stops instead of opening the entry to everyone.
- The root side refuses a config file not owned by root or writable by others, an `http://` API URL that is not
  localhost, and never follows HTTP redirects (they would carry the token elsewhere).
- The service runs in a systemd sandbox (`ProtectSystem=full`, `PrivateTmp`, `NoNewPrivileges`, ...). Because of
  `ProtectSystem=full`, `DEST` cannot be under `/usr`, `/boot` or `/etc`.
- Anything running as the `zabbix` user (zabbix-server, and zabbix-agent2 if it runs on the same host) can request
  a backup. Repeated requests can replace the older **frontend** archives with copies of the current state, but
  not the scheduled ones: **schedule a backup** (see below) so a known-good history is always kept.

## Requirements

- Zabbix server 6.4, 7.x or 8.0 on a systemd Linux host (tested on Debian 13, Zabbix 8.0.0 LTS, MariaDB, nginx frontend, 2 vCPU / 4 GB VPS).
- MySQL/MariaDB or PostgreSQL. The connection settings are read from `/etc/zabbix/zabbix_server.conf`.
  With an empty `DBPassword`, MySQL is reached as root through the local socket and PostgreSQL as the
  `postgres` user.
- `python3` (standard library only), and `mysqldump`/`mariadb-dump` or `pg_dump`.
- An API token of a **Super admin** user (Users → API tokens). Lower roles work too, but some sections
  (users, roles, authentication) will be skipped.
- `EnableGlobalScripts=1` in `zabbix_server.conf`. It is off by default on new installations since Zabbix 7.0.
  Note that it enables **all** global scripts set to run on the server, not just this one.

## Install

```bash
git clone https://github.com/superskunk83/zabbix-backup-ui.git && cd zabbix-backup-ui
# or, from the zip: unzip zabbix-backup-ui-community.zip -d zabbix-backup-ui && cd zabbix-backup-ui
sudo bash install.sh               # installs the files and creates /etc/zabbix-backup-ui.conf
sudo nano /etc/zabbix-backup-ui.conf   # API URL and token, optional Telegram
sudo bash install.sh               # creates the frontend entry
# or, to also set EnableGlobalScripts=1 and restart zabbix-server:
sudo bash install.sh --enable-global-scripts

sudo /usr/local/sbin/zabbix-backup-ui     # first test from the command line
```

The entry is limited to the host group of the `ZBX_SERVER_HOST` host and to the `ZBX_USERGROUP` user group
(Super admins can always run it). Running `install.sh` again updates it instead of creating a duplicate.

**Schedule a backup too** (recommended: these archives are the history that frontend requests cannot rotate away):
```bash
echo '30 3 * * * root /usr/local/sbin/zabbix-backup-ui >/dev/null 2>&1' | sudo tee /etc/cron.d/zabbix-backup-ui
```

## Notes

- `EnableGlobalScripts=1` lets **every** global script with *Execute on: Zabbix server* run, so review
  Alerts → Scripts and keep the right to edit them for Super admins only (the default).
- If the API is not on localhost, use https: the token travels with every request.
- The frontend waits at most 60 seconds for a script. The request helper waits 45: if the backup takes longer,
  the window says it has started and the result arrives only by notification and in the log.
- Logs: `/var/log/zabbix-backup-ui.log` and `journalctl -u zabbix-backup-ui`.
- **The archives contain secrets and are not encrypted**: the database password, your API token (the config file
  is included), media type tokens, and in the database dump also user password hashes, active sessions and the
  values of secret macros. They are root-only (600).
- **Copy them off the server, encrypted**: a backup that lives only on the machine it protects is lost with it.
  For example with [age](https://github.com/FiloSottile/age) and a public key, so the server cannot decrypt them:
  `age -r age1yourpublickey... -o zabbix-conf.tar.gz.age zabbix-conf-....tar.gz`
- `DEST` needs free space for about twice an archive: the work files are kept there, not in `/tmp`
  (a RAM disk on recent distributions).
- Not supported: database TLS options (`DBTLS*`) for a remote database. The frontend entry is found again by
  its name: do not create another global script called "Backup Zabbix configuration".
- **TimescaleDB**: history data lives in chunk tables that `--exclude-table-data` does not skip, so the dump
  can be large. Not handled.
- Database credentials stored in a Vault (`DBVaultPath`) are not supported.
- On SELinux systems (RHEL and clones) zabbix-server may need a policy to write to `/var/lib/zabbix-backup-ui`.

## Uninstall

```bash
sudo bash install.sh --uninstall
```

The archives and `/etc/zabbix-backup-ui.conf` are kept. `EnableGlobalScripts` is left as it is.

## License

MIT, see [LICENSE](LICENSE).
