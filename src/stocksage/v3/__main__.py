"""CLI entrypoint for ``python -m stocksage.v3 <action>``."""

from stocksage.v3.provider import _cli_main

if __name__ == "__main__":
    raise SystemExit(_cli_main())
