"""Start delty od poczatku ostatniego udanego przebiegu, nie od jego konca (GOON-A0)."""
from __future__ import annotations

import uuid
from app import ingest
from app.models.ingest_run import IngestRun


class _Result:
    def __init__(self, value):
        self.value = value

    def scalar_one_or_none(self):
        return self.value


class _Session:
    def __init__(self):
        self.stmt = None

    def execute(self, stmt):
        self.stmt = stmt
        return _Result(None)


def test_delta_reads_started_at_of_last_success():
    s = _Session()
    ingest._last_successful_started_at(s, uuid.uuid4(), "stashdb")
    cols = [c.name for c in s.stmt.selected_columns]
    assert cols == [IngestRun.started_at.key]

