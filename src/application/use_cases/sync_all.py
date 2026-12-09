"""
Everything, in dependency order, in one call.

Full run:     every dataset, every row.
Scoped run:   `debates=N` — every deputy, then only the N most recent sittings
              and what hangs off them: their comptes rendus, the laws on their
              agenda, those laws' amendments, texts and scrutins. The archives
              are still read whole (the AN publishes one per legislature);
              only what is kept in the database is scoped.
"""

from collections.abc import Callable
from datetime import UTC, date, datetime, time, timedelta

from loguru import logger

from src.application.use_cases.collect_agenda import CollectAgenda
from src.application.use_cases.collect_amendments import CollectAmendments
from src.application.use_cases.collect_ballots import CollectBallots
from src.application.use_cases.collect_debates import CollectDebates
from src.application.use_cases.collect_deputies import CollectDeputies
from src.application.use_cases.collect_law_texts import CollectLawTexts
from src.application.use_cases.collect_laws import CollectLaws
from src.application.use_cases.project_agenda import ProjectAgenda
from src.application.use_cases.project_amendments import ProjectAmendments
from src.application.use_cases.project_ballots import ProjectBallots
from src.application.use_cases.project_debates import ProjectDebates
from src.application.use_cases.project_deputies import ProjectDeputies
from src.application.use_cases.project_law_texts import ProjectLawTexts
from src.application.use_cases.project_laws import ProjectLaws
from src.application.use_cases.purge_raw import PurgeRaw
from src.domain.ports.repositories.agenda_repository import AgendaRepository
from src.domain.shared.results import SyncReport


class SyncAll:
    def __init__(
        self,
        *,
        agenda_repository: AgendaRepository,
        collect_deputies: CollectDeputies,
        collect_agenda: CollectAgenda,
        collect_debates: CollectDebates,
        collect_laws: CollectLaws,
        collect_amendments: CollectAmendments,
        collect_ballots: CollectBallots,
        collect_law_texts: CollectLawTexts,
        project_deputies: ProjectDeputies,
        project_laws: ProjectLaws,
        project_agenda: ProjectAgenda,
        project_debates: ProjectDebates,
        project_amendments: ProjectAmendments,
        project_ballots: ProjectBallots,
        project_law_texts: ProjectLawTexts,
        purge_raw: PurgeRaw | None = None,
    ) -> None:
        self._purge_raw = purge_raw
        self._agenda_repository = agenda_repository
        self._collect = {
            "deputies": collect_deputies,
            "agenda": collect_agenda,
            "debates": collect_debates,
            "laws": collect_laws,
            "amendments": collect_amendments,
            "ballots": collect_ballots,
            "law_texts": collect_law_texts,
        }
        self._project = [
            ("deputies", project_deputies),
            # Agenda first: it creates the public.debate rows that laws link to
            # (debate_law). Laws projected before it left every link missing.
            ("agenda", project_agenda),
            ("laws", project_laws),
            ("debates", project_debates),
            ("amendments", project_amendments),
            ("law_texts", project_law_texts),
            ("ballots", project_ballots),
        ]

    async def execute(
        self,
        legislature: int,
        *,
        debates: int | None = None,
        since: date | None = None,
        until: date | None = None,
        on_step: Callable[[str, int, int], None] | None = None,
    ) -> dict[str, dict]:
        """Reports by step, in the order they ran.

        Deputies are only collected by a full run, not by a scoped one.

        The agenda is always collected whole, future sittings included. `debates` or a
        `since`/`until` window then scope what hangs off the sittings.
        """
        reports: dict[str, SyncReport] = {}
        scope = f"{since}..{until}" if since or until else debates or "all"
        logger.info("sync.start legislature={} scope={}", legislature, scope)

        full = debates is None and since is None and until is None
        total = (7 if full else 6) + len(self._project) + (self._purge_raw is not None)

        def begin(step: str) -> None:
            if on_step:
                on_step(step, len(reports), total)

        begin("collect.agenda")
        reports["collect.agenda"] = await self._collect["agenda"].execute(legislature)

        if full:
            begin("collect.deputies")
            reports["collect.deputies"] = await self._collect["deputies"].execute(legislature)
            begin("collect.debates")
            reports["collect.debates"] = await self._collect["debates"].execute(legislature)
            begin("collect.laws")
            reports["collect.laws"] = await self._collect["laws"].execute(legislature)
            begin("collect.amendments")
            reports["collect.amendments"] = await self._collect["amendments"].execute(legislature)
            begin("collect.law_texts")
            reports["collect.law_texts"] = await self._collect["law_texts"].execute(legislature)
            begin("collect.ballots")
            reports["collect.ballots"] = await self._collect["ballots"].execute(legislature)
        else:
            if debates is not None:
                sittings = await self._agenda_repository.latest_held(
                    legislature, debates, before=datetime.now(tz=UTC)
                )
            else:
                start = datetime.combine(since or date(2000, 1, 1), time.min, tzinfo=UTC)
                end = datetime.combine(until or date(2999, 12, 31), time.min, tzinfo=UTC)
                end += timedelta(days=1)
                sittings = await self._agenda_repository.held_between(legislature, start, end)
            agenda_uids = {s.uid for s in sittings}
            compte_rendus = {s.compte_rendu_uid for s in sittings if s.compte_rendu_uid}
            dossiers = set().union(*(s.dossier_uids for s in sittings)) if sittings else set()
            logger.info(
                "sync.scope sittings={} comptes_rendus={} dossiers={}",
                len(agenda_uids),
                len(compte_rendus),
                len(dossiers),
            )
            begin("collect.debates")
            reports["collect.debates"] = await self._collect["debates"].execute(
                legislature, uids=compte_rendus
            )
            begin("collect.laws")
            reports["collect.laws"] = await self._collect["laws"].execute(
                legislature, dossier_uids=dossiers
            )
            begin("collect.amendments")
            reports["collect.amendments"] = _merge(
                "amendment",
                [
                    await self._collect["amendments"].execute(legislature, dossier_uid=d)
                    for d in sorted(dossiers)
                ],
            )
            begin("collect.law_texts")
            reports["collect.law_texts"] = _merge(
                "law_text",
                [
                    await self._collect["law_texts"].execute(legislature, dossier_uid=d)
                    for d in sorted(dossiers)
                ],
            )
            begin("collect.ballots")
            reports["collect.ballots"] = await self._collect["ballots"].execute(
                legislature, agenda_uids=agenda_uids
            )

        for name, use_case in self._project:
            begin(f"project.{name}")
            reports[f"project.{name}"] = await use_case.execute(legislature)

        results = {step: report.as_dict() for step, report in reports.items()}
        if self._purge_raw is not None:
            begin("purge.raw")
            try:
                results["purge.raw"] = await self._purge_raw.execute()
            except Exception:
                logger.exception("purge.raw failed, the sync itself succeeded")
        logger.info("sync.done steps={}", len(results))
        return results


def _merge(entity: str, reports: list[SyncReport]) -> SyncReport:
    """One report for a step run once per dossier."""
    total = SyncReport(entity=entity)
    for r in reports:
        total.processed += r.processed
        total.created += r.created
        total.updated += r.updated
        total.skipped += r.skipped
        total.failed += r.failed
        total.errors.extend(r.errors[: total.ERROR_SAMPLE_SIZE - len(total.errors)])
    return total.finish()
