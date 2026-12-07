"""The notification channels of ralphex: what each channel needs, which channels are on, and
one test message.

It reads and sends as ralphex does. No output holds a secret: the state gives only names, and
`send` cleans the reason of a failure.
"""
import base64
import contextlib
from email.message import EmailMessage
import http.client
import json
import os
import re
import shutil
import signal
import smtplib
import socket
import ssl
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

from . import common
from .ini import cli_config_paths, is_secret_key, ralphex_items, read_config, unquote

# channel: the values without which ralphex does not start
CHANNELS = {
    'telegram': ('notify_telegram_token', 'notify_telegram_chat'),
    'slack': ('notify_slack_token', 'notify_slack_channel'),
    'email': ('notify_smtp_host', 'notify_email_from', 'notify_email_to'),
    'webhook': ('notify_webhook_urls',),
    'custom': ('notify_custom_script',),
}
# more values that a user can fill. notify_smtp_port and notify_smtp_starttls stay commented:
# an empty line of one of them is a parse error.
EXTRA = {'email': ('notify_smtp_username', 'notify_smtp_password')}
CHANNELS_KEY = 'notify_channels'
# comma-separated lists; only for these does an empty repository line replace the global value
LIST_KEYS = (CHANNELS_KEY, 'notify_email_to', 'notify_webhook_urls')
NAME = re.compile(r'[A-Za-z_-]{1,20}')  # other text in notify_channels can be a misplaced secret
# the words that ralphex reads as a switch
SWITCH_ON = ('1', 't', 'T', 'true', 'TRUE', 'True', 'yes', 'YES', 'Yes', 'y', 'on', 'ON', 'On')
SWITCH_OFF = ('0', 'f', 'F', 'false', 'FALSE', 'False', 'no', 'NO', 'No', 'n', 'off', 'OFF', 'Off')
NUMBER = re.compile(r'\+?[0-9]{1,18}')
TIMEOUT_MS = 10000  # what ralphex takes for an unset or zero notify_timeout_ms
MAX_TIMEOUT_MS = 600000
SMTP_PORT = 25  # what a run takes for an unset or zero notify_smtp_port (the template says 587)
LOCAL_HOSTS = ('localhost', '127.0.0.1', '::1')
TELEGRAM_URL = 'https://api.telegram.org/bot{}/sendMessage'
SLACK_URL = 'https://slack.com/api/{}'
# the JSON that a custom script of ralphex reads on stdin
RESULT = {'status': 'success', 'mode': 'test', 'plan_file': '', 'branch': '', 'duration': '0s',
          'files': 0, 'additions': 0, 'deletions': 0}
URL_TEXT = re.compile(r'''(?i)\b[a-z][a-z0-9+.-]*://[^\s"'<>]+''')
NOT_VALID = 'an address or a value is not valid'
READ_LIMIT = 4 * 1024 * 1024
ERROR_LIMIT = 600  # of the whole reason; PART_LIMIT of one answer or output inside it
PART_LIMIT = 200


def values_in(text):
    """{key: value} of the active notify_* lines of the text of a ralphex config."""
    return {key: unquote(value).strip()
            for _, _, section, key, value in ralphex_items(text)
            if section is None and key and key.startswith('notify_')}


def values(path):
    """values_in of one ralphex config file; {} with no file."""
    return values_in(read_config(path)) if path.exists() else {}


def overrides(local):
    """The values of a repository file that replace the global ones."""
    return {key: value for key, value in local.items() if value or key in LIST_KEYS}


def read(repo, paths=None):
    """(global values, repository overrides); repo is None outside a repository.

    paths: the two config files, when the global folder is another one than usual.
    """
    paths = paths or cli_config_paths(repo)
    return values(paths[0]), overrides(values(paths[1])) if repo else {}


def entries(value):
    return [part.strip() for part in (value or '').split(',') if part.strip()]


def named(data):
    """The channel names of notify_channels, in lower case as ralphex compares them."""
    return [name.lower() for name in entries(data.get(CHANNELS_KEY))]


def missing(data, channel):
    """The needed keys of channel that have no value in data."""
    return [key for key in CHANNELS[channel]
            if not (entries(data.get(key)) if key in LIST_KEYS else data.get(key))]


def lacking(repo, channel):
    """The needed keys that stop `--on`.

    The channel goes into the global file, so every repository needs the values there. A
    repository file of this repository must not remove them either.
    """
    own, local = read(repo)
    absent = set(missing(own, channel)) | set(missing({**own, **local}, channel))
    return [key for key in CHANNELS[channel] if key in absent]


def prepare_keys(channel):
    return CHANNELS[channel] + EXTRA.get(channel, ())


def switched(path, channel, on):
    """The (section, key, value) line that turns channel on or off in path, or None."""
    names = entries(values(path).get(CHANNELS_KEY))
    others = [name for name in names if name.lower() != channel]
    if on == (len(others) < len(names)):
        return None
    return None, CHANNELS_KEY, ', '.join(others + [channel] if on else others)


def unknown_names(data):
    """The names of notify_channels that are no channel, as an output can show them."""
    return [name if NAME.fullmatch(name) else '<not a name>'
            for name in entries(data.get(CHANNELS_KEY)) if name.lower() not in CHANNELS]


def stoppers(datas):
    """The notification settings that stop every run of ralphex: [(kind, key, detail)].

    datas: the notify_* values of the global file and, in a repository, of the repository file.
    ralphex reads each file on its own, so `parse` (detail: the number of the file) counts for
    each one. `missing` (detail: the channel that is on) and `unknown` (detail: the name) count
    as ralphex merges the two files.
    """
    found = [('parse', key, number) for number, data in enumerate(datas)
             for key in parse_errors(data)]
    merged = {**datas[0], **(overrides(datas[1]) if len(datas) > 1 else {})}
    active = named(merged)
    found += [('missing', key, channel) for channel in CHANNELS if channel in active
              for key in missing(merged, channel)]
    return found + [('unknown', CHANNELS_KEY, name) for name in unknown_names(merged)]


def state(repo, paths=None):
    """{on, unknown, channels, repo_path, repo_overrides}, as ralphex merges the two files."""
    paths = paths or cli_config_paths(repo)
    own, local = read(repo, paths)
    data = {**own, **local}
    active = named(data)
    return {'on': [channel for channel in CHANNELS if channel in active],
            'unknown': unknown_names(data),
            'channels': {channel: {'on': channel in active, 'missing': missing(data, channel)}
                         for channel in CHANNELS},
            'repo_path': str(paths[1]) if repo else None,
            'repo_overrides': sorted(local)}


class SendError(Exception):
    """A send that failed. Its text can still hold a secret: `send` cleans it."""


def parse_errors(data):
    """The keys of data with a value, also an empty one, that ralphex cannot parse."""
    switch = (SWITCH_ON + SWITCH_OFF).__contains__
    checks = {'notify_timeout_ms': NUMBER.fullmatch, 'notify_smtp_port': NUMBER.fullmatch,
              'notify_smtp_starttls': switch, 'notify_on_error': switch,
              'notify_on_complete': switch}
    return [key for key, good in checks.items() if key in data and not good(data[key])]


def bad_values(data, channel):
    """The keys that a send on channel reads and that ralphex cannot parse; a run stops on each."""
    reads = ('notify_timeout_ms',)
    if channel == 'email':
        reads += ('notify_smtp_port', 'notify_smtp_starttls')
    return [key for key in parse_errors(data) if key in reads]


def secrets_of(data):
    """Each secret text of data: the secret values, their parts and their login forms."""
    found = [value for key, value in data.items() if is_secret_key(key)]
    token = data.get('notify_telegram_token', '')
    found.append(token.partition(':')[2])
    user, password = data.get('notify_smtp_username', ''), data.get('notify_smtp_password', '')
    if password:
        found += [f'\0{user}\0{password}', f'{user}\0{user}\0{password}']
    for url in entries(data.get('notify_webhook_urls')):
        try:
            parts = urllib.parse.urlsplit(url)
        except ValueError:
            continue
        inner = [parts.path.strip('/'), parts.query, *parts.path.split('/'),
                 *(pair.partition('=')[2] for pair in parts.query.split('&'))]
        found += [url, *(part for part in inner if len(part) >= 6)]
        if parts.password:
            login = [urllib.parse.unquote(parts.username or ''),
                     urllib.parse.unquote(parts.password)]
            found += [parts.password, login[1], ':'.join(login)]
    return [text for text in found if text]


def forms(secret):
    """secret as an error text can hold it: raw, quoted for a URL or by repr, and base64."""
    raw = secret.encode('utf-8')
    return {secret, repr(secret)[1:-1], urllib.parse.quote(secret),
            urllib.parse.quote(secret, safe=''), urllib.parse.quote_plus(secret),
            base64.b64encode(raw).decode().rstrip('='),
            base64.urlsafe_b64encode(raw).decode().rstrip('=')}


def clean(text, data):
    """text on one line, with no secret of data and no URL. Cut it only after this."""
    text = str(text).replace('\\/', '/')  # a JSON answer can write `/` this way
    hidden = {form for secret in secrets_of(data) for form in forms(secret)}
    for form in sorted(hidden, key=len, reverse=True):
        text = re.sub(re.escape(form), '[hidden]', text, flags=re.IGNORECASE)
    return ' '.join(URL_TEXT.sub('[url]', text).split())


def attempt(action):
    """None when action() succeeds, else the reason; it can hold a secret until `clean`."""
    try:
        action()
    except SendError as exc:
        return str(exc)
    except urllib.error.URLError as exc:
        return str(exc.reason)
    except http.client.InvalidURL:
        return NOT_VALID
    except (OSError, http.client.HTTPException, subprocess.SubprocessError) as exc:
        return str(exc) or type(exc).__name__
    except ValueError:  # the text can quote a part of a value
        return NOT_VALID
    except Exception as exc:  # no traceback: its text could hold a secret
        return type(exc).__name__
    return None


def remaining(deadline):
    return max(deadline - time.monotonic(), 0.1)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect would take a token or the message to another address."""

    def redirect_request(self, *args, **kwargs):
        return None


def open_url(request, timeout):
    return urllib.request.build_opener(NoRedirect).open(request, timeout=timeout)


def fetch(url, body, headers, deadline):
    """The answer of one request (a GET with no body); a SendError for a status other than 2xx."""
    try:
        request = urllib.request.Request(url, data=body, headers=headers)
        with open_url(request, remaining(deadline)) as answer:
            return answer.read(READ_LIMIT).decode('utf-8', 'replace')
    except urllib.error.HTTPError as exc:
        text = exc.read(READ_LIMIT).decode('utf-8', 'replace')
        exc.close()
        raise SendError(f'HTTP {exc.code}: {text}') from None


def api_call(url, payload, headers, deadline, field):
    """The JSON answer of a service; a SendError with its field when `ok` is not true."""
    body = None
    if payload is not None:
        headers = {**headers, 'Content-Type': 'application/json; charset=utf-8'}
        body = json.dumps(payload).encode('utf-8')
    text = fetch(url, body, headers, deadline)
    try:
        answer = json.loads(text)
        ok = answer.get('ok') is True
    except (ValueError, AttributeError):
        raise SendError('the answer is not the JSON of the service') from None
    if not ok:
        raise SendError(f'the service refused it: {answer.get(field)}')
    return answer


def send_telegram(data, text, deadline):
    chat = data['notify_telegram_chat']
    number = re.fullmatch(r'[+-]?[0-9]+', chat)
    payload = {'chat_id': chat if number else '@' + chat, 'text': text,
               'disable_web_page_preview': True}
    url = TELEGRAM_URL.format(data['notify_telegram_token'])
    error = attempt(lambda: api_call(url, payload, {}, deadline, 'description'))
    if error is not None:
        hint = ' (ralphex adds an @ to a name: write it with no @)' if chat.startswith('@') else ''
        raise SendError(clean(error, data)[:PART_LIMIT] + hint)


def slack_channel_id(name, headers, deadline):
    """As ralphex: a value that does not start with C or U is the name of a public channel."""
    if name.startswith(('C', 'U')):
        return name
    query = ''
    while time.monotonic() < deadline:
        answer = api_call(SLACK_URL.format('conversations.list') + query, None, headers,
                          deadline, 'error')
        for channel in answer.get('channels') or []:
            if channel.get('name') == name:
                return channel.get('id')
        cursor = (answer.get('response_metadata') or {}).get('next_cursor')
        if not cursor:
            raise SendError(f'ralphex finds no public channel with the name {name}: use the '
                            'channel ID, or the name with no #')
        query = '?' + urllib.parse.urlencode({'cursor': cursor})
    raise SendError('the channel list did not end in time (notify_timeout_ms): use the channel ID')


def send_slack(data, text, deadline):
    headers = {'Authorization': f"Bearer {data['notify_slack_token']}"}
    channel = slack_channel_id(data['notify_slack_channel'], headers, deadline)
    api_call(SLACK_URL.format('chat.postMessage'), {'channel': channel, 'text': text}, headers,
             deadline, 'error')


def post_hook(url, text, deadline):
    """One POST of the plain text to url, with the login of the address as ralphex sends it."""
    parts = urllib.parse.urlsplit(url)
    if parts.scheme.lower() not in ('http', 'https') or not parts.hostname:
        raise SendError('not an http or https address')
    headers = {'Content-Type': 'text/plain; charset=utf-8'}
    if parts.username is not None:
        login = f"{urllib.parse.unquote(parts.username)}:" \
                f"{urllib.parse.unquote(parts.password or '')}"
        headers['Authorization'] = 'Basic ' + base64.b64encode(login.encode('utf-8')).decode()
        url = parts._replace(netloc=parts.netloc.rpartition('@')[2]).geturl()
    fetch(url, text.encode('utf-8'), headers, deadline)


def send_webhook(data, text, deadline):
    urls = entries(data['notify_webhook_urls'])
    failed = []
    for number, url in enumerate(urls, 1):
        error = attempt(lambda: post_hook(url, text, deadline))
        if error is not None:
            failed.append(f'URL {number} of {len(urls)}: {clean(error, data)[:PART_LIMIT]}')
    if failed:
        raise SendError('; '.join(failed))


def send_email(data, text, deadline):
    host = data['notify_smtp_host']
    port = int(data.get('notify_smtp_port') or 0) or SMTP_PORT
    starttls = data.get('notify_smtp_starttls') in SWITCH_ON
    user, password = data.get('notify_smtp_username'), data.get('notify_smtp_password')
    login = bool(user and password)  # ralphex logs in only with both
    if login and not starttls and host.lower() not in LOCAL_HOSTS:
        raise SendError(f'no login without TLS to {host}: set notify_smtp_starttls = true')

    def deliver():
        mail = EmailMessage()
        mail['From'] = data['notify_email_from']
        mail['To'] = ', '.join(entries(data['notify_email_to']))
        mail['Subject'] = 'ralphex notification'
        mail.set_content(text)
        server = smtplib.SMTP(host, port, local_hostname='localhost',
                              timeout=remaining(deadline))
        try:
            if starttls:
                server.starttls(context=ssl.create_default_context())
            if login:
                server.login(user, password)
            refused = server.send_message(mail)
            if refused:
                raise SendError(f'the server refused {len(refused)} of the recipients')
            with contextlib.suppress(OSError):  # the message is out already
                server.quit()
        finally:
            server.close()

    error = attempt(deliver)
    if error is not None:
        unset = '' if data.get('notify_smtp_port') else ' (notify_smtp_port is not set)'
        raise SendError(f"{host} port {port}{unset}, STARTTLS {'on' if starttls else 'off'}: "
                        f'{clean(error, data)[:PART_LIMIT]}')


def script_program(value):
    """The program of notify_custom_script: `~/` is the home folder, a bare name is on PATH.

    A relative path is refused: a run would start that file from each repository.
    """
    if value.startswith('~/'):
        value = os.path.expanduser('~') + value[1:]
    if os.path.isabs(value):
        return value
    if '/' in value or os.sep in value:
        raise SendError('notify_custom_script is a relative path: use a full path or ~/')
    endings = os.environ.get('PATHEXT', '').split(os.pathsep) if common.WINDOWS else []
    for folder in os.environ.get('PATH', '').split(os.pathsep):
        for ending in ['', *filter(None, endings)]:
            found = os.path.join(folder, value + ending)
            if os.path.isabs(folder) and os.path.isfile(found) and os.access(found, os.X_OK):
                return found
    raise SendError(f'notify_custom_script is not on PATH: {value}')


def stop_script(proc):
    """End the script and the processes that it started."""
    if common.WINDOWS:
        common.kill_tree(proc.pid)
        proc.kill()
    else:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(proc.pid, signal.SIGKILL)
    proc.wait()


def send_custom(data, text, deadline):
    """As ralphex: no arguments, the JSON of a result on stdin, exit code 0 is a success."""
    program = script_program(data['notify_custom_script'])
    batch = common.WINDOWS and program.lower().endswith(('.cmd', '.bat'))
    folder = tempfile.mkdtemp(prefix='ap-notify-')  # no repository file changes the run
    try:
        # files, not pipes: a process that the script leaves behind cannot hold the send
        with tempfile.TemporaryFile() as stdin, tempfile.TemporaryFile() as output:
            stdin.write(json.dumps(RESULT, separators=(',', ':')).encode('utf-8'))
            stdin.seek(0)
            proc = subprocess.Popen(
                ['cmd', '/C', program] if batch else [program], stdin=stdin, stdout=output,
                stderr=subprocess.STDOUT, cwd=folder, start_new_session=not common.WINDOWS,
                **common.NO_WINDOW)
            try:
                code = proc.wait(timeout=remaining(deadline))
            except subprocess.TimeoutExpired:
                stop_script(proc)
                raise SendError('the script did not end in time (notify_timeout_ms)') from None
            if code:
                output.seek(max(0, output.seek(0, os.SEEK_END) - READ_LIMIT))
                said = clean(output.read().decode('utf-8', 'replace'), data)[-PART_LIMIT:]
                raise SendError(f'exit code {code}' + (f': {said}' if said else ''))
    finally:
        shutil.rmtree(folder, ignore_errors=True)


SENDERS = {'telegram': send_telegram, 'slack': send_slack, 'email': send_email,
           'webhook': send_webhook, 'custom': send_custom}


def send(data, channel):
    """Send one test message on channel with data, the values of the global file.

    One attempt. None after a success; else the reason, with no secret and no URL. The caller
    refuses missing and bad values first.
    """
    timeout = int(data.get('notify_timeout_ms') or 0) or TIMEOUT_MS
    deadline = time.monotonic() + min(timeout, MAX_TIMEOUT_MS) / 1000
    text = (f'autopilot test message from {socket.gethostname()}\n\n'
            'Notifications of ralphex arrive here.\n')
    error = attempt(lambda: SENDERS[channel](data, text, deadline))
    return None if error is None else clean(error, data)[:ERROR_LIMIT]
