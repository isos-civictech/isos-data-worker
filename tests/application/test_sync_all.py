from datetime import date

from src.application.use_cases.sync_all import SyncAll
from src.domain.shared.results import SyncReport


class Step:
    def __init__(self):
        self.calls = 0

    async def execute(self, legislature, **scope):
        self.calls += 1
        return SyncReport(entity="step")


class NoSittings:
    async def held_between(self, legislature, start, end):
        return []


def build():
    collect = {
        f"collect_{name}": Step()
        for name in (
            "deputies",
            "agenda",
            "debates",
            "laws",
            "amendments",
            "law_texts",
            "ballots",
        )
    }
    project = {
        f"project_{name}": Step()
        for name in (
            "deputies",
            "agenda",
            "debates",
            "laws",
            "amendments",
            "law_texts",
            "ballots",
        )
    }
    return SyncAll(agenda_repository=NoSittings(), **collect, **project), collect


async def test_a_full_sync_collects_the_deputies():
    sync, collect = build()

    await sync.execute(17)

    assert collect["collect_deputies"].calls == 1


async def test_a_sync_by_period_leaves_the_deputies_alone():
    sync, collect = build()

    await sync.execute(17, since=date(2026, 12, 1), until=date(2026, 12, 7))

    assert collect["collect_deputies"].calls == 0
    assert collect["collect_agenda"].calls == 1
