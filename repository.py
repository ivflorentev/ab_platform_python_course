import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from core import Conflict, Experiment


class ExperimentNotFound(LookupError):
    pass


class ExperimentRepository:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS experiments (id TEXT PRIMARY KEY, status TEXT NOT NULL, data TEXT NOT NULL)"
            )

    @contextmanager
    def _connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        try:
            with db:
                yield db
        finally:
            db.close()

    def add(self, experiment: Experiment) -> None:
        with self._connect() as db:
            db.execute(
                "INSERT INTO experiments VALUES (?, ?, ?)",
                (experiment.id, experiment.status, json.dumps(experiment.snapshot())),
            )

    def get(self, experiment_id: str) -> Experiment:
        with self._connect() as db:
            row = db.execute(
                "SELECT data FROM experiments WHERE id=?", (experiment_id,)
            ).fetchone()
        if row is None:
            raise ExperimentNotFound(experiment_id)
        return Experiment.restore(json.loads(row[0]))

    def recent(self):
        with self._connect() as db:
            rows = db.execute("SELECT data FROM experiments ORDER BY rowid DESC LIMIT 100")
            for (payload,) in rows:
                yield Experiment.restore(json.loads(payload))

    def complete(self, experiment: Experiment) -> None:
        with self._connect() as db:
            cursor = db.execute(
                "UPDATE experiments SET status=?, data=? WHERE id=? AND status='RUNNING'",
                (experiment.status, json.dumps(experiment.snapshot()), experiment.id),
            )
            if cursor.rowcount != 1:
                raise Conflict("Experiment already completed")
