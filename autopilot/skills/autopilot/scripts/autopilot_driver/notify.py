"""The notification channels of ralphex: what each channel needs and which channels are on.

It reads as ralphex does. Nothing here returns the value of a setting, so no output can hold a
secret.
"""
import re

from .ini import cli_config_paths, ralphex_items, read_config, unquote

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


def values(path):
    """{key: value} of the active notify_* lines of one ralphex config; {} with no file."""
    if not path.exists():
        return {}
    return {key: unquote(value).strip()
            for _, _, section, key, value in ralphex_items(read_config(path))
            if section is None and key and key.startswith('notify_')}


def overrides(local):
    """The values of a repository file that replace the global ones."""
    return {key: value for key, value in local.items() if value or key in LIST_KEYS}


def read(repo):
    """(global values, repository overrides); repo is None outside a repository."""
    paths = cli_config_paths(repo)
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


def state(repo):
    """{on, unknown, channels, repo_path, repo_overrides}, as ralphex merges the two files."""
    own, local = read(repo)
    data = {**own, **local}
    active = named(data)
    unknown = [name if NAME.fullmatch(name) else '<not a name>'
               for name in entries(data.get(CHANNELS_KEY)) if name.lower() not in CHANNELS]
    return {'on': [channel for channel in CHANNELS if channel in active],
            'unknown': unknown,
            'channels': {channel: {'on': channel in active, 'missing': missing(data, channel)}
                         for channel in CHANNELS},
            'repo_path': str(cli_config_paths(repo)[1]) if repo else None,
            'repo_overrides': sorted(local)}
