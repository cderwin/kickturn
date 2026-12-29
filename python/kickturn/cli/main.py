"""The `kickturn` command."""

import click

from kickturn.cli.migrate import migrate
from kickturn.cli.server import serve


@click.group()
def main() -> None:
    """kickturn: intervals.icu activity archive and stats."""


main.add_command(serve)
main.add_command(migrate)


if __name__ == "__main__":
    main()
