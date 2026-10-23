"""Compatibility facade and command-line entry point.

Use ``search_domain`` for new code. This file remains so existing integrations
that imported ``agent_search`` continue to work.
"""

from search_domain import *  # noqa: F401,F403
from search_domain.demo import run_demo
from search_domain.cli import main


if __name__ == "__main__":
    main()
