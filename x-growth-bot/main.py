"""Entry point for the X growth bot template."""

from orchestrator import Orchestrator


def main() -> None:
    bot = Orchestrator()
    bot.run()


if __name__ == "__main__":
    main()
