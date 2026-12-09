from unittest.mock import AsyncMock, MagicMock

import pytest

from src.application.use_cases.init_database import InitDatabase
from src.application.use_cases.sync_all import SyncAll
from src.domain.shared.results import SyncReport

NAMES = ("deputies", "agenda", "laws", "amendments", "ballots")


def _use_case():
    use_case = MagicMock()
    use_case.execute = AsyncMock(side_effect=lambda *a, **k: SyncReport(entity="x").finish())
    return use_case


def _purge():
    purge = MagicMock()
    purge.execute = AsyncMock(return_value={})
    return purge


def _check(seen, reports):
    assert [done for _, done, _ in seen] == list(range(len(reports)))
    assert {total for _, _, total in seen} == {len(reports)}
    assert [step for step, _, _ in seen] == list(reports)


@pytest.mark.parametrize("scope", [{}, {"debates": 1}])
async def test_a_sync_announces_every_step_it_runs(scope):
    repository = MagicMock()
    repository.latest_held = AsyncMock(return_value=[])
    sync = SyncAll(
        agenda_repository=repository,
        purge_raw=_purge(),
        **{
            f"{kind}_{name}": _use_case()
            for kind in ("collect", "project")
            for name in (*NAMES, "debates", "law_texts")
        },
    )
    seen = []

    reports = await sync.execute(17, on_step=lambda *event: seen.append(event), **scope)

    _check(seen, reports)


async def test_the_initialisation_announces_every_step_it_runs():
    init = InitDatabase(
        purge_raw=_purge(),
        **{f"{kind}_{name}": _use_case() for kind in ("collect", "project") for name in NAMES},
    )
    seen = []

    reports = await init.execute(17, on_step=lambda *event: seen.append(event))

    _check(seen, reports)
