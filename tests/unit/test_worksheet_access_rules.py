"""ADR-047 5b：可見範圍真值表（`can_access`）與 SQL 版（`visibility_clause`）。"""
from __future__ import annotations

import pytest
from sqlalchemy.dialects import postgresql

from ddm_v2.auth.deps import CurrentUser
from ddm_v2.services.v2.access_rules import can_access, can_see_drafts, visibility_clause

ME, OTHER = "E001", "E002"


def _u(role: str | None) -> CurrentUser:
    return CurrentUser(employee_no=ME, roles=[role] if role else [], site_ids=[])


# (角色, status, owner) → 可見
TABLE = [
    # draft、自己擁有
    ("admin", "draft", ME, True), ("approver", "draft", ME, True), ("analyst", "draft", ME, True), (None, "draft", ME, True),  # viewer 自己的（實際不會有）
    # draft、別人擁有
    ("admin", "draft", OTHER, True), ("approver", "draft", OTHER, True),
    ("analyst", "draft", OTHER, False),
    (None, "draft", OTHER, False),  # viewer 同 analyst：不讀別人的草稿（2026-12-29 Q2 改判）
    # draft、擁有者 NULL（舊資料）
    ("admin", "draft", None, True), ("approver", "draft", None, True),
    ("analyst", "draft", None, False), (None, "draft", None, False),
    # approved／retired：人人可讀，含 NULL 擁有者
    *[(r, st, o, True) for r in ("admin", "approver", "analyst", None) for st in ("approved", "retired")
      for o in (ME, OTHER, None)],
]


@pytest.mark.parametrize("role,status,owner,expected", TABLE)
def test_can_access_truth_table(role, status, owner, expected):
    assert can_access(_u(role), status, owner) is expected


def test_table_covers_every_combination():
    assert len({(r, s, o) for r, s, o, _ in TABLE}) == 4 * 3 * 3


def test_multi_role_user_uses_highest_role():
    u = CurrentUser(employee_no=ME, roles=["viewer", "analyst"], site_ids=[])
    assert can_access(u, "draft", OTHER) is False
    assert can_access(CurrentUser(employee_no=ME, roles=["analyst", "approver"], site_ids=[]), "draft", OTHER) is True


@pytest.mark.parametrize("role,expect", [
    ("admin", "true"), ("approver", "true"),
    ("analyst", "owner_employee_no = "), (None, "owner_employee_no = "),
])
def test_visibility_clause_shape_follows_the_same_rule(role, expect):
    sql = str(visibility_clause(_u(role)).compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))
    assert expect.lower() in sql.lower()
    if role in ("analyst", None):
        assert "status != 'draft'" in sql or "status <> 'draft'" in sql


@pytest.mark.parametrize("role,owner,expected", [
    ("admin", ME, True), ("admin", OTHER, True), ("admin", None, True),
    ("approver", OTHER, True), ("approver", None, True),
    ("analyst", ME, True), ("analyst", OTHER, False), ("analyst", None, False),
    (None, ME, True), (None, OTHER, False), (None, None, False),
])
def test_can_see_drafts_is_owner_or_approver_regardless_of_status(role, owner, expected):
    """S1：未確認草稿是個人暫存，不隨工時表核准公開；與 status 無關（函式根本不收 status）。"""
    assert can_see_drafts(_u(role), owner) is expected


def test_access_rules_module_does_not_import_fastapi():
    import subprocess
    import sys

    code = "import sys, ddm_v2.services.v2.access_rules; sys.exit(1 if 'fastapi' in sys.modules else 0)"
    assert subprocess.run([sys.executable, "-c", code], check=False).returncode == 0
