"""The classifier of the model router: its provider, where that comes from and the key state.

Nothing here returns the value of a key.
"""
import os

from .ini import merged, router_config_paths, unquote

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
