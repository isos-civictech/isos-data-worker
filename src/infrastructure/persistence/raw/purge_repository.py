"""
Purge of `raw` rows that are already in `public` and cannot change any more.

Kept on purpose: scrutins themselves, and amendments examined in séance (`AN`):
the ballot projection matches scrutins to them. The archives in S3 stay, so
anything removed here can be collected again.
"""

from datetime import date

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncEngine

from src.domain.ports.repositories.raw_purge import RawPurge

PROJECTED_BALLOT = """
    b.date < :before
    AND EXISTS (
        SELECT 1 FROM public.deputy_vote dv
        JOIN public.ballot p ON p.id = dv.ballot_id
        WHERE p.external_id = b.uid
    )
"""

SELECTS = {
    "ballot_vote": f"""
        SELECT v.id FROM raw.ballot_vote v
        JOIN raw.ballot b ON b.uid = v.ballot_uid
        WHERE {PROJECTED_BALLOT}
    """,
    "ballot_group": f"""
        SELECT g.id FROM raw.ballot_group g
        JOIN raw.ballot b ON b.uid = g.ballot_uid
        WHERE {PROJECTED_BALLOT}
    """,
    "amendment": """
        SELECT a.id FROM raw.amendment a
        WHERE a.deposited_at < :before
          AND a.examined_by IS DISTINCT FROM 'AN'
          AND (a.sort IS NOT NULL OR a.state LIKE 'Irrecevable%' OR a.state IN ('Retiré', 'effacé'))
          AND EXISTS (SELECT 1 FROM public.amendment p WHERE p.external_id = a.uid)
    """,
}


DUPLICATE_INTERVENTIONS = """
    SELECT i.id FROM raw.intervention i
    JOIN raw.debate_point point ON point.id = i.debate_point_id
    WHERE EXISTS (
        SELECT 1 FROM public.debate d
        WHERE d.external_id = coalesce(
            (
                SELECT a.uid FROM raw.agenda_item a
                WHERE a.compte_rendu_uid = point.debate_uid
                ORDER BY (a.state = 'Supprimé') ASC, a.start_at
                LIMIT 1
            ),
            point.debate_uid
        )
        AND length(trim(coalesce(d.content, ''))) > 0
    )
"""

DUPLICATES = {
    "intervention": DUPLICATE_INTERVENTIONS,
    "law_article": """
        SELECT a.id FROM raw.law_article a
        WHERE EXISTS (
            SELECT 1 FROM public.law_text t
            JOIN public.law_article p ON p.law_text_id = t.id
            WHERE t.external_id = a.texte_uid AND p.position = a.position
              AND length(trim(coalesce(p.content, ''))) > 0
        )
    """,
    "ballot_vote": """
        SELECT v.id FROM raw.ballot_vote v
        WHERE EXISTS (
            SELECT 1 FROM public.deputy_vote dv
            JOIN public.ballot b ON b.id = dv.ballot_id
            JOIN public.deputy d ON d.id = dv.deputy_id
            WHERE b.external_id = v.ballot_uid AND d.external_id = v.deputy_uid
        )
    """,
}


class SqlRawPurge(RawPurge):
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def purge(self, before: date, *, dry_run: bool = False) -> dict[str, int]:
        return await self._apply(SELECTS, {"before": before}, dry_run=dry_run)

    async def purge_duplicates(self, *, dry_run: bool = False) -> dict[str, int]:
        return await self._apply(DUPLICATES, {}, dry_run=dry_run)

    async def _apply(
        self, selects: dict[str, str], params: dict, *, dry_run: bool
    ) -> dict[str, int]:
        counts: dict[str, int] = {}
        async with self._engine.begin() as connection:
            for table, select in selects.items():
                if dry_run:
                    statement = f"SELECT count(*) FROM ({select}) AS doomed"
                    counts[table] = (
                        await connection.execute(sa.text(statement), params)
                    ).scalar() or 0
                else:
                    statement = f"DELETE FROM raw.{table} WHERE id IN ({select})"
                    counts[table] = (
                        await connection.execute(sa.text(statement), params)
                    ).rowcount
        return counts
