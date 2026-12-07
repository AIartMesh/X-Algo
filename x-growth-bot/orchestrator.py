"""Coordinate radar, storage, and future content workflows."""

from db import Database
from radar import Radar


class Orchestrator:
    def __init__(self) -> None:
        self.db = Database()
        self.radar = Radar()

    def run(self) -> None:
        """Run one safe, manually reviewed workflow cycle."""
        print("X Growth Bot template ready. Add your workflow here.")
        # Example: collect candidates, save them, and require human review
        # before any publishing or engagement action.
        self.db.initialize()
        candidates = self.radar.collect()
        print(f"Collected {len(candidates)} candidate(s).")
