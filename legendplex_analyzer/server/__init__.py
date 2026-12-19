"""The local web server: routes for the browser interface, protection, binary frames of events.

``create_app`` builds the application, ``serve`` and ``main`` start it on 127.0.0.1 and open the browser.
"""
from __future__ import annotations


def create_app(*args, **kwargs):
    from .app import create_app as _create_app
    return _create_app(*args, **kwargs)


def serve(*args, **kwargs):
    from .app import serve as _serve
    return _serve(*args, **kwargs)


def main(*args, **kwargs):
    from .app import main as _main
    return _main(*args, **kwargs)


__all__ = ["create_app", "serve", "main"]
