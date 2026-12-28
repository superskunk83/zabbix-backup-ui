#!/usr/bin/env python3
"""zbx_backup_api.py - Zabbix API helper for zabbix-backup-ui.

  --export DIR                 readable export of the configuration (YAML + JSON)
  --notify TEXT                Telegram notification (only if TG_TOKEN and TG_CHAT are set)
  --create-script CMD NAME     create/update the frontend global script
  --delete-script NAME         remove it

Settings: /etc/zabbix-backup-ui.conf. Secrets are never printed.
"""
import json, os, stat, sys, urllib.parse, urllib.request

CONF = '/etc/zabbix-backup-ui.conf'
st = os.stat(CONF)
if os.geteuid() == 0 and (st.st_uid != 0 or st.st_mode & (stat.S_IWGRP | stat.S_IWOTH)):
    raise SystemExit(f'{CONF} must be owned by root and not writable by group/others')
CFG = {}
for line in open(CONF, encoding='utf-8'):
    line = line.strip()
    if '=' in line and not line.startswith('#'):
        k, v = line.split('=', 1); CFG[k.strip()] = v.strip().strip('"').strip("'")
URL = CFG.get('ZBX_API_URL') or 'http://127.0.0.1/zabbix/api_jsonrpc.php'
_u = urllib.parse.urlsplit(URL)
if _u.scheme not in ('http', 'https') or (_u.scheme == 'http' and _u.hostname not in ('127.0.0.1', 'localhost', '::1')):
    raise SystemExit('ZBX_API_URL must be https, or http only on localhost (the token travels with every request)')

class ApiError(Exception): pass

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Never follow redirects: urllib would resend the Authorization header to the new location."""
    def redirect_request(self, *a, **k): return None
# on localhost ignore http_proxy: the token would go to the proxy in clear text
_opener = urllib.request.build_opener(_NoRedirect, *([urllib.request.ProxyHandler({})] if _u.scheme == 'http' else []))
_tg_opener = urllib.request.build_opener(_NoRedirect)

def api(method, params, tok=None, timeout=60):
    h = {'Content-Type': 'application/json-rpc'}
    if tok: h['Authorization'] = 'Bearer ' + tok
    req = urllib.request.Request(URL, json.dumps({'jsonrpc': '2.0', 'method': method, 'params': params, 'id': 1}).encode(), h)
    r = json.load(_opener.open(req, timeout=timeout))
    if 'error' in r: raise ApiError(f"{method}: {r['error'].get('data') or r['error'].get('message')}")
    return r['result']

class Session:
    """API token if set, otherwise user.login / user.logout."""
    def __enter__(self):
        self.login = not CFG.get('ZBX_API_TOKEN')
        if self.login:
            if not (CFG.get('ZBX_API_USER') and CFG.get('ZBX_API_PASS')):
                raise SystemExit(f'set ZBX_API_TOKEN (or ZBX_API_USER and ZBX_API_PASS) in {CONF}')
            self.tok = api('user.login', {'username': CFG['ZBX_API_USER'], 'password': CFG['ZBX_API_PASS']})
        else:
            self.tok = CFG['ZBX_API_TOKEN']
        return self.tok
    def __exit__(self, *a):
        if self.login:
            try: api('user.logout', [], self.tok)
            except Exception: pass

# ---------------------------------------------------------------- export
EXPORT = [  # file, configuration.export key, .get method for the ids, id field, extra params
    ('template-groups', 'template_groups', 'templategroup.get', 'groupid', {}),
    ('host-groups',     'host_groups',     'hostgroup.get',     'groupid', {}),
    ('templates',       'templates',       'template.get',      'templateid', {}),
    ('hosts',           'hosts',           'host.get',          'hostid', {}),
    ('maps',            'maps',            'map.get',           'sysmapid', {}),
    ('images',          'images',          'image.get',         'imageid', {}),
    ('media-types',     'mediaTypes',      'mediatype.get',     'mediatypeid', {}),
]
GET = [  # file, method, params
    ('dashboards',      'dashboard.get',      {'output': 'extend', 'selectPages': 'extend', 'selectUsers': 'extend', 'selectUserGroups': 'extend'}),
    ('actions',         'action.get',         {'output': 'extend', 'selectFilter': 'extend', 'selectOperations': 'extend',
                                               'selectRecoveryOperations': 'extend', 'selectUpdateOperations': 'extend'}),
    ('users',           'user.get',           {'output': 'extend', 'selectMedias': 'extend', 'selectUsrgrps': ['usrgrpid', 'name'],
                                               'selectRole': ['roleid', 'name']}),
    ('user-groups',     'usergroup.get',      {'output': 'extend', 'selectHostGroupRights': 'extend',
                                               'selectTemplateGroupRights': 'extend', 'selectTagFilters': 'extend'}),
    ('roles',           'role.get',           {'output': 'extend', 'selectRules': 'extend'}),
    ('global-macros',   'usermacro.get',      {'output': 'extend', 'globalmacro': True}),
    ('scripts',         'script.get',         {'output': 'extend'}),
    ('maintenances',    'maintenance.get',    {'output': 'extend', 'selectHostGroups': ['groupid', 'name'], 'selectHosts': ['hostid', 'host'],
                                               'selectTimeperiods': 'extend', 'selectTags': 'extend'}),
    ('discovery-rules', 'drule.get',          {'output': 'extend', 'selectDChecks': 'extend'}),
    ('regexps',         'regexp.get',         {'output': 'extend', 'selectExpressions': 'extend'}),
    ('correlations',    'correlation.get',    {'output': 'extend', 'selectFilter': 'extend', 'selectOperations': 'extend'}),
    ('services',        'service.get',        {'output': 'extend', 'selectParents': ['serviceid', 'name'], 'selectTags': 'extend',
                                               'selectStatusRules': 'extend', 'selectProblemTags': 'extend'}),
    ('sla',             'sla.get',            {'output': 'extend', 'selectSchedule': 'extend', 'selectServiceTags': 'extend'}),
    ('proxies',         'proxy.get',          {'output': 'extend'}),
    ('reports',         'report.get',         {'output': 'extend', 'selectUsers': 'extend', 'selectUserGroups': 'extend'}),
    ('connectors',      'connector.get',      {'output': 'extend', 'selectTags': 'extend'}),
    ('settings',        'settings.get',       {'output': 'extend'}),
    ('housekeeping',    'housekeeping.get',   {'output': 'extend'}),
    ('autoregistration','autoregistration.get', {'output': 'extend'}),
    ('authentication',  'authentication.get', {'output': 'extend'}),
]


def export(folder):
    os.makedirs(folder, exist_ok=True)
    errors, done = [], []
    with Session() as tok:
        size = CFG.get('EXPORT_BATCH') or '20'
        size = max(1, int(size)) if size.isdecimal() else 20
        for name, key, method, field, extra in EXPORT:
            try:
                objs = api(method, dict({'output': [field, 'name']}, **extra), tok)
            except Exception as e:
                errors.append(f'{name}: {e}'); continue
            if not objs: continue
            names = {o[field]: o.get('name', o[field]) for o in objs}
            ids = list(names)
            parts, failed = [], []
            # small batches: one huge configuration.export can hit the PHP memory/time limits (HTTP 500)
            def run(chunk):
                try:
                    parts.append(api('configuration.export', {'format': 'yaml', 'options': {key: chunk}}, tok, timeout=180))
                except Exception as e:
                    if len(chunk) == 1: failed.append(f'{names[chunk[0]]} ({e})')
                    else:
                        half = len(chunk) // 2; run(chunk[:half]); run(chunk[half:])
            for i in range(0, len(ids), size): run(ids[i:i + size])
            if len(parts) == 1:
                with open(os.path.join(folder, name + '.yaml'), 'w', encoding='utf-8') as f: f.write(parts[0])
            elif parts:
                os.makedirs(os.path.join(folder, name), exist_ok=True)
                for n, y in enumerate(parts, 1):
                    with open(os.path.join(folder, name, f'part-{n:03d}.yaml'), 'w', encoding='utf-8') as f: f.write(y)
            done.append(f'{name} ({len(ids) - len(failed)})')
            for x in failed: errors.append(f'{name}: {x}')
        for name, method, par in GET:
            try:
                r = api(method, par, tok)
                with open(os.path.join(folder, name + '.json'), 'w', encoding='utf-8') as f:
                    json.dump(r, f, ensure_ascii=False, indent=1)
                done.append(f'{name} ({len(r) if isinstance(r, list) else 1})')
            except Exception as e:
                errors.append(f'{name}: {e}')
    if errors:
        with open(os.path.join(folder, 'ERRORS.txt'), 'w', encoding='utf-8') as f: f.write('\n'.join(errors) + '\n')
    print('exported: ' + ', '.join(done))
    for e in errors: print('skipped: ' + e, file=sys.stderr)
    if not done: raise SystemExit('nothing exported')

# ---------------------------------------------------------------- notification
def notify(text):
    token, chat = CFG.get('TG_TOKEN'), CFG.get('TG_CHAT')
    if not (token and chat): return  # notifications disabled
    data = urllib.parse.urlencode({'chat_id': chat, 'text': text, 'disable_web_page_preview': 'true'}).encode()
    try: _tg_opener.open(f'https://api.telegram.org/bot{token}/sendMessage', data, timeout=20)
    except Exception: raise SystemExit('Telegram notification failed')  # no URL (with the token) in the logs

# ---------------------------------------------------------------- frontend global script
def create_script(cmd, name):
    with Session() as tok:
        server = CFG.get('ZBX_SERVER_HOST') or 'Zabbix server'
        h = api('host.get', {'output': ['hostid', 'host'], 'selectHostGroups': ['groupid', 'name'],
                             'filter': {'host': server}}, tok)
        if not h:  # fail closed: groupid 0 would show the entry on every host
            raise SystemExit(f"Host '{server}' not found: set ZBX_SERVER_HOST in {CONF}.")
        groups = h[0]['hostgroups']
        g = next((x for x in groups if x['name'] == 'Zabbix servers'), groups[0] if groups else None)
        ugname = CFG.get('ZBX_USERGROUP') or 'Zabbix administrators'
        ug = api('usergroup.get', {'output': ['usrgrpid', 'name'], 'filter': {'name': ugname}}, tok)
        if not ug:  # fail closed: never fall back to "all users"
            raise SystemExit(f"User group '{ugname}' not found: set ZBX_USERGROUP in {CONF} to an existing group.")
        par = {
            'name': name, 'type': 0, 'execute_on': 1, 'command': cmd, 'scope': 2, 'menu_path': 'Backup',
            'groupid': g['groupid'] if g else '0', 'usrgrpid': ug[0]['usrgrpid'], 'host_access': 3,
            'confirmation': 'Back up the Zabbix configuration now? It usually takes 10-30 seconds.',
            'description': 'Saves the Zabbix configuration (no history) on the Zabbix server. Installed by zabbix-backup-ui.',
        }
        old = api('script.get', {'output': ['scriptid'], 'filter': {'name': name}}, tok)
        if old:
            par['scriptid'] = old[0]['scriptid']; api('script.update', par, tok); what = 'updated'
        else:
            api('script.create', par, tok); what = 'created'
        where = f"on host '{h[0]['host']}' (group '{g['name']}')" if h and g else f"on ALL hosts (host '{server}' not found)"
        who = f"user group '{ugname}'"
        print(f"Global script '{name}' {what} {where}, menu 'Backup'; allowed: {who} and Super admins.")

def delete_script(name):
    with Session() as tok:
        old = api('script.get', {'output': ['scriptid'], 'filter': {'name': name}}, tok)
        if old: api('script.delete', [x['scriptid'] for x in old], tok); print('Global script removed.')

if __name__ == '__main__':
    a = sys.argv[1:]
    if a[:1] == ['--export'] and len(a) == 2: export(a[1])
    elif a[:1] == ['--notify'] and len(a) == 2: notify(a[1])
    elif a[:1] == ['--create-script'] and len(a) == 3: create_script(a[1], a[2])
    elif a[:1] == ['--delete-script'] and len(a) == 2: delete_script(a[1])
    else: raise SystemExit(__doc__)
