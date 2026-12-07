"""Small SQLite persistence layer for the starter template."""

import sqlite3
from pathlib import Path


class Database:
    def __init__(self, path: str = "x-growth-bot.sqlite3") -> None:
        self.path = Path(path)

    def initialize(self) -> None:
        with sqlite3.connect(self.path) as connection:
            connection.execute(
                "CREATE TABLE IF NOT EXISTS candidates "
                "(id INTEGER PRIMARY KEY, content TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending')"
            )

    def add_candidate(self, content: str) -> int:
        with sqlite3.connect(self.path) as connection:
            cursor = connection.execute(
                "INSERT INTO candidates (content, status) VALUES (?, 'pending')", (content,)
            )
            return int(cursor.lastrowid)
