import threading

from videolingo_cli.config_context import (
    DEFAULT_CONFIG_PATH,
    REPOSITORY_ROOT,
    get_config_path,
    resolve_config_path,
    set_config_path,
    use_config_path,
)

lock = threading.RLock()


def _yaml_parser():
    # CLI argument validation must not import the heavyweight runtime stack.
    from ruamel.yaml import YAML

    parser = YAML()
    parser.preserve_quotes = True
    return parser


def load_key(key, config_path=None):
    path = resolve_config_path(config_path) if config_path else get_config_path()
    with lock:
        with path.open('r', encoding='utf-8') as file:
            data = _yaml_parser().load(file)

    keys = key.split('.')
    value = data
    for k in keys:
        if isinstance(value, dict) and k in value:
            value = value[k]
        else:
            raise KeyError(f"Key '{k}' not found in configuration")
    return value


def update_key(key, new_value, config_path=None):
    path = resolve_config_path(config_path) if config_path else get_config_path()
    with lock:
        parser = _yaml_parser()
        with path.open('r', encoding='utf-8') as file:
            data = parser.load(file)

        keys = key.split('.')
        current = data
        for k in keys[:-1]:
            if isinstance(current, dict) and k in current:
                current = current[k]
            else:
                return False

        if isinstance(current, dict) and keys[-1] in current:
            current[keys[-1]] = new_value
            with path.open('w', encoding='utf-8') as file:
                parser.dump(data, file)
            return True
        raise KeyError(f"Key '{keys[-1]}' not found in configuration")


def get_joiner(language):
    if language in load_key('language_split_with_space'):
        return " "
    if language in load_key('language_split_without_space'):
        return ""
    raise ValueError(f"Unsupported language code: {language}")


if __name__ == "__main__":
    print(load_key('language_split_with_space'))
