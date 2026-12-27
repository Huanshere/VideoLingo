"""Widgets that show one key of config.yaml and save it when the user changes it.

Every key is optional: a config.yaml from before a setting existed shows the default and gets the
key (and its section) when the user changes it. Keyword arguments, such as `key`, go to Streamlit.
"""
import streamlit as st

from core.utils.config_utils import load_key_or, save_settings


def _save(path, current, value, rerun=True):
    if value != current:
        save_settings({path: value})
        if rerun:
            st.rerun()
    return value


def config_input(label, path, rerun=False, default="", **kwargs):
    """Text input; surrounding spaces of the entered text are dropped."""
    current = str(load_key_or(path, default) or "")
    return _save(path, current, st.text_input(label, value=current, **kwargs).strip(), rerun)


def config_toggle(label, path, default=False, **kwargs):
    current = bool(load_key_or(path, default))
    return _save(path, current, st.toggle(label, value=current, **kwargs))


def config_select(label, path, options, default=None, **kwargs):
    """Select box over {value: label}. Without a default, an unknown configured value selects nothing."""
    values = list(options)
    current = load_key_or(path, default)
    index = values.index(current) if current in values else (None if default is None else values.index(default))
    selected = st.selectbox(label, values, index=index, format_func=options.get, **kwargs)
    return selected if selected is None else _save(path, current, selected)
