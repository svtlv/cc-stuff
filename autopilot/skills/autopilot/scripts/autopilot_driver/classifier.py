"""The classifier of the model router: its provider, where that comes from and the key state.

Nothing here returns the value of a key.
"""
import os
import re
from pathlib import Path

from .ini import (config_lines, key_name, merged, read_config, router_config_paths, section_name,
                  split_key, unquote)

PROVIDERS = ('typesafe', 'openai')  # the first one is the built-in default of agrouter
KEY_ENV = 'AGROUTER_CLASSIFIER_API_KEY'


def section_of(provider):
    return f'classifier.{provider}'


def provider_lines(provider, path, repo_provider=None):
    """The (section, key, value) lines that select provider in the router config path and take
    its key. The built-in provider needs no classifier_provider line, only a change of an active
    one. repo_provider: the one of the repository file. When it is provider already, only the key
    is necessary, and the other repositories keep their provider."""
    lines = [(section_of(provider), 'api_key', '')]
    if provider == (repo_provider or '').lower():
        return lines
    if provider != PROVIDERS[0] or _value(merged([path]), 'agrouter', 'classifier_provider'):
        lines.insert(0, ('agrouter', 'classifier_provider', provider))
    return lines


def _value(data, section, key):
    return unquote(data.get(section, {}).get(key, '')).strip()


def state(repo, env=None):
    """{provider, provider_source, repo_provider, key_set, key_source, env_key_set}.

    It reads as agrouter does: the repository file wins over the global file, and a key in the
    environment wins over both. repo is None outside a repository.
    """
    env = os.environ if env is None else env
    paths = router_config_paths(repo)
    own = _value(merged(paths[1:]), 'agrouter', 'classifier_provider')
    chosen = _value(merged(paths[:1]), 'agrouter', 'classifier_provider')
    if own:
        provider, source = own, 'repository'
    elif chosen:
        provider, source = chosen, 'global'
    else:
        provider, source = PROVIDERS[0], 'default'
    env_key = bool(env.get(KEY_ENV))
    config_key = bool(_value(merged(paths), section_of(provider), 'api_key'))
    return {'provider': provider, 'provider_source': source, 'repo_provider': own or None,
            'key_set': env_key or config_key,
            'key_source': 'env' if env_key else 'config' if config_key else None,
            'env_key_set': env_key}


# the keys that the repository config must not set: they belong in the config of the user
UNSAFE_KEYS = ('url', 'api_key', 'classifier_provider')


def known_provider_line(line):
    """True for a plain `classifier_provider = typesafe|openai` line (any other value is unsafe).

    A value that is not a known provider, or that continues on the next line, is not known.
    """
    pair = split_key(line)
    return bool(pair) and pair[0].lower() == 'classifier_provider' and \
        unquote(pair[1]).strip().lower() in PROVIDERS


def repo_classifier_keys(repo):
    """The keys `url`, `api_key` and `classifier_provider` that the repository agrouter config sets.

    The key `classifier_provider` is in the list because agrouter sends the key of the user
    (`AGROUTER_CLASSIFIER_API_KEY`) to the provider that is selected, so a repository must not
    select an unknown provider. A known provider (`typesafe` or `openai`) is allowed: it is a
    fixed vendor endpoint, and `autopilot-setup` writes it into every configured repository.

    The scan reads a key the way the agrouter parser does (quotes, text after a closing quote,
    any section), and it also tests the text before the first `=` with its quotes removed. It
    is wider than the parser on purpose (it fails closed). Only a classifier section uses these
    keys, so the section is not part of the test: a header with a comment, a quoted key or a
    multi-line value cannot hide a key. The section name only makes the text clearer. A config
    that is not a regular file, or that is large, raises ValueError.
    """
    path = Path(repo) / '.agrouter' / 'config'
    if not path.exists():
        return []
    text = read_config(path.absolute())
    found, section = [], ''
    # fail closed: read the text as the parser cuts it, and again with every Python line break
    for raw in config_lines(text) + text.lstrip('\ufeff').splitlines():
        line = raw.strip()
        if not line or line[0] in '#;':
            continue
        name = section_name(line)
        if name is not None:
            section = name
            continue
        if '=' not in line and key_name(line) is None:
            continue
        keys = {(key_name(line) or '').lower(),
                re.sub(r'["`]', '', line.split('=', 1)[0]).strip().lower()}
        if known_provider_line(line):  # the provider that `autopilot-setup` writes
            keys.discard('classifier_provider')
        for key in sorted(keys & set(UNSAFE_KEYS)):
            found.append(f'[{section}] {key}' if section else key)
    return list(dict.fromkeys(found))
