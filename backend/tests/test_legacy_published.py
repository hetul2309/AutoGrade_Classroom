"""
A published assignment with grades from before flag_type existed must be the same
after the migration as before it: the stored rows, and what every endpoint returns.
Uses a throwaway PostgreSQL schema in the database named by DATABASE_URL.
"""

import json

from app.database import engine
from tests import legacy_snapshot as legacy

# Keys the change added to responses, with the only value a legacy row may have.
ADDED = {
    "flag_type": None,
    "display_reasoning": None,
    "scan_status": "unscanned",
    "scan_score": None,
    "scan_detail": None,
    "scanned_at": None,
}


def without_added_keys(new, old):
    if isinstance(old, dict):
        for key in new.keys() - old.keys():
            assert new[key] == ADDED[key], f"{key} = {new[key]!r}"
        return {key: without_added_keys(new[key], old[key]) for key in old}
    if isinstance(old, list):
        assert len(new) == len(old)
        return [without_added_keys(n, o) for n, o in zip(new, old)]
    return new


def old_columns(rows, like):
    return {t: [{k: row[k] for k in old} for row, old in zip(rows[t], like[t], strict=True)]
            for t in like}


async def test_migration_and_endpoints_leave_published_results_unchanged(tmp_path):
    expected = json.loads(legacy.EXPECTED.read_text(encoding="utf-8"))
    sub, flagged = legacy.SUBMISSIONS[legacy.ALICE][0], legacy.ASSIGNMENT_ID

    async with legacy.LegacyDatabase(tmp_path) as db:
        await legacy.run_alembic(db.engine, legacy.BEFORE_REVISION)
        await legacy.seed(db.engine, db.folder)
        before = await legacy.table_rows(db.engine)
        await legacy.run_alembic(db.engine, "head")

        async def assert_unchanged():
            after = await legacy.table_rows(db.engine)
            assert old_columns(after, before) == before
            assert {r["scan_status"] for r in after["submissions"]} == {"unscanned"}
            assert {r["flag_type"] for r in after["grades"]} == {"None"}
            read = await legacy.read_api(db.client)
            assert without_added_keys(read, expected) == expected

        await assert_unchanged()

        # Every action that could rewrite a result is refused
        teacher = legacy.auth(legacy.TEACHER)
        for path in (
            f"/admin/assignments/{flagged}/security-scan",
            f"/admin/assignments/{flagged}/trigger-grading",
            f"/admin/assignments/{flagged}/trigger-grading?recheck_all=true",
            f"/admin/submissions/{sub}/recheck",
            f"/admin/submissions/{sub}/clear-security-flag",
        ):
            resp = await db.client.post(path, headers=teacher)
            assert resp.status_code == 409, f"{path}: {resp.text}"
        published = await db.client.post(
            f"/admin/assignments/{flagged}/publish-results", headers=teacher
        )
        assert published.status_code == 200
        await assert_unchanged()
    await engine.dispose()
