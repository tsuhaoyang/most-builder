"""詞彙名稱的英文翻譯（ADR-040 D4、V5 第二刀）：`work_vocab_items.name_zh` → `name_en`。

**狀態不新增欄位**：沿用 ADR-032 D5 的 `i18n_review_state`（`entity_type='vocab_item'`、`field='name'`）。
- `name_en IS NULL` ＝待翻譯（`never_translated`，已在英文覆核分頁的待審清單）；
- 機器翻譯寫入：`name_en` ＋ 側表 `source='machine'` ＝機器翻譯、待覆核（`unreviewed`）；
- 人在覆核分頁標已覆核 → `source='human'`（既有 `mark_reviewed`，不在這裡）。
所以覆核走既有分頁，不另做一套。`name_en_state`（missing｜machine｜stale｜reviewed）由 `i18n_service.classify` 算，單一判準。

**權威語言是 zh-TW**：中文名 → 英文名是常態。**名稱本身是英文**（例：英文工單上傳，`name_zh` 存的是英文）時反過來
（Howard 2026-12-17，ADR-040 D4 追記）：原文移到 `name_en`（不是機器譯文，原樣保留），機器翻出的中文寫進 `name_zh`，
`attributes.name_zh_machine` 記「中文是機器翻譯、待覆核」；人改過或確認中文名（`PATCH /vocab/{id}` 帶 `name_zh`）就清掉。
原英文在 `name_en`，`vocab_candidate_service.names_of` 會比對它，所以之後同一個英文字仍對到這個詞彙。
翻出來沒有中文字（例：型號 K2X）就只補 `name_en`、中文名不動。工具（`EXCLUDED_KINDS`）在這個方向也可翻：
`name_en` 是原文、不是機器譯名，LB 的 tool_id 不受影響。譯文不進 TMU。
**不覆蓋人填的值**：只翻 `name_en IS NULL` 的；寫入時鎖列重查，名稱或英文名在外送期間被改了就不寫。
**術語表**：只取「已覆核或人填（沒有機器側表列）」的正式詞彙，且名稱出現在這次要翻的文字裡（ADR-040 D4：
每次只送用到的詞彙）。機器譯名在覆核前不當術語，避免錯誤譯名擴散。超過 48 字的名稱、與已選詞衝突的
（英文不分大小寫相同、同一中文在兩條）一律略過，不讓一個壞詞彙害整份術語表被 ai_service 拒絕。
**降級**：開關關、設定不合格、ai_service 不可用、額度用完 → 不動資料（維持待翻譯），回報 `ai_error` 分類。
外部回應當不可信輸入：譯名要過 `_clean_en`（去控制字元、不得含漢字、長度、去句尾標點），不合格該筆略過。
外送期間不持鎖：先讀成純資料，外送後才逐筆鎖列重查再寫。（讀取交易仍開著，只有讀，沒有鎖。）
"""
from __future__ import annotations

import logging
import re
import unicodedata
import uuid
from dataclasses import dataclass, field

from sqlalchemy import Text, cast, select
from sqlalchemy.ext.asyncio import AsyncSession

from ddm_v2.ai_integration.errors import AiServiceError, AiServiceErrorKind
from ddm_v2.ai_integration.translate import (
    MAX_ITEMS,
    MAX_TERM_CHARS,
    GlossaryEntry,
    TranslateInputError,
    TranslateItem,
    validate_glossary,
)
from ddm_v2.ai_integration.translate_runtime import TranslateRuntime, get_runtime_async
from ddm_v2.models.v2.i18n import I18nReviewState
from ddm_v2.models.v2.vocab import WorkVocabItem
from ddm_v2.services.v2 import i18n_service
from ddm_v2.services.v2.audit_service import log_audit
from ddm_v2.services.v2.vocab_candidate_service import (
    MAX_NAME,
    ORIGIN_KEY,
    ZH_MACHINE_KEY,
    clean_name,
    normalize,
    origin_is_en,
    zh_is_machine,
)

logger = logging.getLogger(__name__)

ENTITY_TYPE = "vocab_item"
FIELD = "name"
# 一次請求最多翻幾個：qwen2.5:7b 約每筆 1 秒，請求要在代理逾時（約 60 秒）前回來；剩下的由 `remaining` 告知，呼叫端再按
MAX_PER_CALL = 40
BATCH_MAX_WAIT_S = 90.0
BATCH_LOCK_WAIT_S = 10.0  # 別的批次在跑時最多等這麼久，等不到就回「忙碌」，不讓請求掛住
_CJK = re.compile("[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\u3040-\u30ff\uac00-\ud7af]")
# 句尾標點一律拿掉（Howard 2026-12-18：只去句尾，句中的逗號、括號保留）
_TRAILING_PUNCT = re.compile(r"[\s.。．,，、;；:：!！?？]+$")
# 側表狀態 → 給前端的名稱
_STATE_OF_STATUS = {"never_translated": "missing", "unreviewed": "machine", "stale": "stale", None: "reviewed"}
# 工具（kind='tool'）不翻：LB 匯出以 `name_en` 產生 tool_id（lb_projection/tools.py），未覆核的機器譯名不能進 LB。
# lb-projection 決定「只信已覆核譯名」之前維持排除。
EXCLUDED_KINDS = ("tool",)
# 組成術語表時可用的狀態：已覆核，或沒有覆核紀錄（人填、匯入）；機器翻譯與過期的不用
GLOSSARY_STATES = frozenset({"reviewed", "unverified", "original"})
_LATIN = re.compile("[A-Za-z]")
# 英文原名移到 name_en 時也擋試算表公式開頭（與 `_clean_en` 同一條）
_FORMULA_START = "=+@"
__all__ = ["ORIGIN_KEY", "ZH_MACHINE_KEY", "origin_is_en", "zh_is_machine"]


@dataclass(frozen=True)
class Translated:
    id: uuid.UUID
    name_en: str
    name_zh: str | None = None  # 英文原名翻成中文時才有（None＝中文名沒動）


@dataclass(frozen=True)
class Skipped:
    id: uuid.UUID
    # changed：外送期間名稱或英文名被改；invalid：譯文不合格；failed：ai_service 該筆失敗；
    # excluded：這一類詞彙不翻（見 EXCLUDED_KINDS）；no_text：名稱沒有中文也沒有英文字母（例：純數字），不翻；
    # zh_conflict：翻出的中文名和這個 SKU 同類的另一個候選重名，不寫（請人填）
    reason: str


@dataclass
class TranslateOutcome:
    translated: list[Translated] = field(default_factory=list)
    skipped: list[Skipped] = field(default_factory=list)
    remaining: int = 0
    ai_error: str | None = None  # 分類（disabled、unreachable、quota_exceeded…）；不含 URL 或上游訊息


def clean_text_out(raw: str) -> str:
    """句子用的清理（同 `clean_name`，但不限 200 字）：NFKC、去格式／控制字元、合併空白、去頭尾。"""
    t = unicodedata.normalize("NFKC", raw or "")
    t = "".join(" " if unicodedata.category(c) == "Cc" else c for c in t
                if unicodedata.category(c) not in {"Cf", "Cs", "Zl", "Zp"})
    return re.sub(r"\s+", " ", t).strip()


def _latin_only(s: str) -> bool:
    """譯名只收拉丁字母、數字、標點、符號與空白：擋西里爾／希臘等同形字、組合記號與私用區字元。"""
    for ch in s:
        cat = unicodedata.category(ch)
        if cat[0] == "L":
            if not unicodedata.name(ch, "").startswith("LATIN"):
                return False
        elif cat[0] in "MC" or cat == "Zl" or cat == "Zp":
            return False
    return True


def _clean_en(raw: str, source_zh: str, *, max_len: int = MAX_NAME, sentence: bool = False) -> str | None:
    """外部譯文 → 要存的英文；不合格回 None。過長不截斷（不能悄悄截成另一個意思）。"""
    if len(raw) > max_len or len(unicodedata.normalize("NFKC", raw)) > max_len:
        return None
    s = clean_text_out(raw) if sentence else clean_name(raw)
    if sentence or not source_zh.rstrip().endswith(("。", ".")):  # WI 句子一律去句尾標點；名稱保留原文就有的句點
        s = _TRAILING_PUNCT.sub("", s)
    if not s or _CJK.search(s) or not _latin_only(s) or s[0] in ("=+-@" if sentence else "=+@"):
        # 開頭 = + @（句子再加 -）：試算表公式注入。詞彙名稱保留 - 開頭（例：-5V rail）
        return None
    return s


NO_CJK = ""  # `_clean_zh` 的哨兵：譯文乾淨但沒有中文字（例：型號照抄）


def _clean_zh(raw: str) -> str | None:
    """外部中文譯文 → 要存的中文名。不合格（過長、清完是空的、公式開頭）回 None；
    乾淨但沒有中文字（型號照抄）回 `NO_CJK`，由呼叫端只補英文名。"""
    if len(raw) > MAX_NAME or len(unicodedata.normalize("NFKC", raw)) > MAX_NAME:
        return None
    from ddm_v2.nlp.normalization import to_zh_tw

    s = _TRAILING_PUNCT.sub("", to_zh_tw(clean_name(raw)))  # 機器譯文可能夾簡體：一律轉台灣繁體
    if not s or s[0] in _FORMULA_START:
        return None
    return s if _CJK.search(s) else NO_CJK


def name_en_state(name_zh: str, name_en: str | None, row: I18nReviewState | None) -> str:
    """`missing`｜`machine`｜`unverified`｜`stale`｜`reviewed`：沿用 ADR-032 D6 的判準（單一函式）。

    D6 把「有譯文但沒有側表列」也歸 `unreviewed`；這裡把它獨立叫 `unverified`（人填或匯入、沒有覆核紀錄），
    不標成「機器翻譯」：它不是機器翻的。`machine` 只留給側表標了機器／舊灌值／未翻譯的。"""
    status = i18n_service.classify(
        name_zh, name_en, row.source if row else None, row.source_sha256 if row else None,
        row.target_sha256 if row else None)
    if status == "unreviewed" and row is None:
        return "unverified"
    return _STATE_OF_STATUS[status]


def state_of(v: WorkVocabItem, row: I18nReviewState | None) -> str:
    """詞彙的英文名狀態；名稱原本是英文（英文名是原文）時是 `original`：不是譯文，英文覆核不審它。"""
    if v.name_en and origin_is_en(v):
        return "original"
    return name_en_state(v.name_zh, v.name_en, row)


async def states_for(session: AsyncSession, items: list[WorkVocabItem]) -> dict[uuid.UUID, str]:
    """一次查出一批詞彙的 `name_en_state`。"""
    if not items:
        return {}
    rows = {r.scope_key: r for r in (await session.execute(
        select(I18nReviewState).where(
            I18nReviewState.entity_type == ENTITY_TYPE, I18nReviewState.field == FIELD,
            I18nReviewState.locale == "en", I18nReviewState.scope_key.in_([str(v.id) for v in items]))
    )).scalars()}
    return {v.id: state_of(v, rows.get(str(v.id))) for v in items}


# ── 術語表 ──────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class _Term:
    en: str
    zh: str
    aliases: tuple[str, ...]


def _ok_term(s: object) -> bool:
    return isinstance(s, str) and bool(s.strip()) and len(s) <= MAX_TERM_CHARS and not re.search("[\x00-\x1f\x7f]", s)


async def _reviewed_terms(session: AsyncSession) -> list[_Term]:
    """可當術語的正式詞彙：有英文名，狀態是已覆核或沒有覆核紀錄（`GLOSSARY_STATES`）。
    機器翻譯待覆核與覆核後又改過（stale）的不用：過期的配對會被 ai_service 當固定譯名強制套用。"""
    rows = (await session.execute(
        select(WorkVocabItem, I18nReviewState)
        .outerjoin(I18nReviewState, (I18nReviewState.entity_type == ENTITY_TYPE)
                   & (I18nReviewState.scope_key == cast(WorkVocabItem.id, Text))
                   & (I18nReviewState.field == FIELD) & (I18nReviewState.locale == "en"))
        .where(WorkVocabItem.status == "active", WorkVocabItem.deleted_at.is_(None),
               WorkVocabItem.is_active.is_(True), WorkVocabItem.name_en.is_not(None))
    )).all()
    out: list[_Term] = []
    for v, st in rows:
        if state_of(v, st) not in GLOSSARY_STATES:
            continue
        if not (_ok_term(v.name_zh) and _ok_term(v.name_en)) or zh_is_machine(v):
            continue  # 中文名是機器翻的、還沒人看過：不當固定譯名
        raw = (v.attributes or {}).get("aliases") or []
        # zh_aliases 是中文同義詞：英文別名（例：合併進來的候選英文名）不送
        aliases = (tuple(dict.fromkeys(a for a in raw if _ok_term(a) and _CJK.search(a) and a != v.name_zh))[:5]
                   if isinstance(raw, list) else ())
        out.append(_Term(v.name_en, v.name_zh, aliases))
    return out


def _word_in(term: str, text: str) -> bool:
    return re.search(r"(?<![A-Za-z0-9])" + re.escape(term.casefold()) + r"(?![A-Za-z0-9])", text.casefold()) is not None


def build_glossary(texts: list[str], terms: list[_Term], *, limit: int = 100) -> list[GlossaryEntry]:
    """這批文字用到的術語（名稱或同義詞出現在文字裡）。較長的中文名優先；衝突的略過。"""
    hits = [t for t in terms if any(z in x for x in texts for z in (t.zh, *t.aliases))
            or any(_word_in(t.en, x) for x in texts)]  # 英文原文（英→中）也看英文名（整個字才算，pin 不中 pinion）
    hits.sort(key=lambda t: (-len(t.zh), t.zh))
    seen_en: set[str] = set()
    seen_zh: set[str] = set()
    out: list[GlossaryEntry] = []
    for t in hits:
        zhs = [t.zh, *t.aliases]
        aliases = tuple(a for a in t.aliases if a not in seen_zh)
        if t.en.casefold() in seen_en or t.zh in seen_zh or len(set(zhs)) != len(zhs):
            continue
        seen_en.add(t.en.casefold())
        seen_zh.update((t.zh, *aliases))
        out.append(GlossaryEntry(en=t.en, zh=t.zh, zh_aliases=aliases))
        if len(out) >= limit:
            break
    validate_glossary(out)  # 這裡不會丟（上面已排除）；萬一漏了就是 bug，不外送
    return out


# ── 翻譯 ────────────────────────────────────────────────────────────────────

async def translate_missing_names(
    session: AsyncSession, *, actor: str, ids: list[uuid.UUID] | None = None, sku_id: uuid.UUID | None = None,
    limit: int = MAX_PER_CALL, runtime: TranslateRuntime | None = None,
) -> TranslateOutcome:
    """補翻譯 `name_en` 為空的詞彙。`ids`＝指定這幾筆；`sku_id`＝這個 SKU 的候選物件；都不給＝正式詞彙。"""
    out = TranslateOutcome()
    rt = runtime or await get_runtime_async()
    if not rt.available or rt.client is None or rt.guard is None:
        out.ai_error = (rt.reason.value if rt.reason else "disabled")
        return out
    stmt = select(WorkVocabItem).where(
        WorkVocabItem.deleted_at.is_(None), WorkVocabItem.is_active.is_(True), WorkVocabItem.name_en.is_(None))
    if ids is not None:
        stmt = stmt.where(WorkVocabItem.id.in_(ids))
    elif sku_id is not None:
        stmt = stmt.where(WorkVocabItem.status == "candidate", WorkVocabItem.candidate_sku_id == sku_id)
    else:
        stmt = stmt.where(WorkVocabItem.status == "active")
    rows = (await session.execute(stmt.order_by(WorkVocabItem.created_at, WorkVocabItem.id))).scalars().all()
    todo: list[tuple[uuid.UUID, str, str]] = []  # (id, 原文, 原文語言 zh｜en)
    for v in rows:
        name = clean_name(v.name_zh)
        if _CJK.search(name):
            if v.kind in EXCLUDED_KINDS:
                out.skipped.append(Skipped(v.id, "excluded"))  # 中→英的機器譯名會變成 LB tool_id
            else:
                todo.append((v.id, name, "zh"))
        elif _LATIN.search(name):
            todo.append((v.id, name, "en"))  # 名稱本身是英文：翻成中文
        else:
            out.skipped.append(Skipped(v.id, "no_text"))
    # 一批不超過這個人現在的額度（每分鐘／每日）：超過的留在 remaining，下一次再送
    limit = max(1, min(limit, MAX_PER_CALL, MAX_ITEMS, rt.guard.available(actor) or 1))
    out.remaining = max(0, len(todo) - limit)
    todo = todo[:limit]
    if not todo:
        return out
    terms = await _reviewed_terms(session)
    glossary = build_glossary([n for _i, n, _l in todo], terms)
    # 外送前先結束讀取交易（此前只有查詢）：外送最長約 100 秒，不能佔著 DB 連線
    await session.commit()
    receipt = None
    try:
        receipt = rt.guard.charge(actor, len(todo))
        results = await _call(rt, todo, glossary)
        if len(results) != len(todo):
            raise AiServiceError(AiServiceErrorKind.CONTRACT_MISMATCH)
    except AiServiceError as err:
        if receipt is not None:
            rt.guard.refund(receipt)  # 沒翻成就退額度，使用者看到的是真正原因
        out.ai_error = err.kind.value
        out.remaining = len(todo) + out.remaining
        return out
    except TranslateInputError:
        if receipt is not None:
            rt.guard.refund(receipt)
        logger.error("vocab translation: invalid input built by MOST (bug)")
        out.ai_error = "internal_error"
        out.remaining = len(todo) + out.remaining
        return out
    except BaseException:
        if receipt is not None:
            rt.guard.refund(receipt)  # 非預期例外或被取消：沒翻成，退額度再往外拋
        raise
    for (vid, name, lang), res in zip(todo, results, strict=True):
        if res is None:
            out.skipped.append(Skipped(vid, "failed"))
            continue
        if lang == "en":
            zh = _clean_zh(res.text)
            if zh is None:
                out.skipped.append(Skipped(vid, "invalid"))
                continue
            outcome = await _write_from_en(session, vid, name, zh or None, res, actor)
            if isinstance(outcome, Translated):
                out.translated.append(outcome)
            else:
                out.skipped.append(Skipped(vid, outcome))
            continue
        en = _clean_en(res.text, name)
        if en is None:
            out.skipped.append(Skipped(vid, "invalid"))
            continue
        if await _write(session, vid, name, en, res, actor):
            out.translated.append(Translated(vid, en))
        else:
            out.skipped.append(Skipped(vid, "changed"))
    return out


@dataclass(frozen=True)
class _Result:
    text: str
    model: str | None
    prompt_version: str | None
    run_ref: str | None
    note: str | None  # 規則回報（批次才有）


def _report_note(reports: dict[str, list[str]] | None) -> str | None:
    flagged = [k for k, v in (reports or {}).items() if v]
    return ("規則回報：" + "、".join(flagged)) if flagged else None


async def _call(rt: TranslateRuntime, todo: list[tuple[uuid.UUID, str, str]],
                glossary: list[GlossaryEntry]) -> list[_Result | None]:
    client = rt.client
    assert client is not None

    def target(lang: str) -> str:
        return "zh" if lang == "en" else "en"

    if len(todo) == 1:  # 單筆較快（同步 flow，不用輪詢；一樣附規則回報）
        _vid, text, lang = todo[0]
        try:
            tr = await client.translate(text, source=lang, target=target(lang), glossary=glossary)  # type: ignore[arg-type]
        except AiServiceError as err:
            if err.kind is AiServiceErrorKind.MODEL_OUTPUT_INVALID:
                return [None]  # 只有這一筆輸出格式不合規：和批次的 failed 筆同樣處理
            raise
        return [_Result(tr.text, tr.model_served, tr.prompt_version, tr.run_id, _report_note(tr.reports))]
    batch = await client.translate_batch(
        [TranslateItem(str(i), n, lang, target(lang)) for i, n, lang in todo],  # type: ignore[arg-type]
        glossary=glossary, key_namespace="vocab-name",
        max_wait_s=BATCH_MAX_WAIT_S, lock_wait_s=BATCH_LOCK_WAIT_S)
    out: list[_Result | None] = []
    for r in batch.items:
        if r.status != "ok" or r.translation is None:
            out.append(None)
            continue
        out.append(_Result(r.translation, r.model_served, r.prompt_version, r.provenance_id, _report_note(r.reports)))
    return out


async def _write(session: AsyncSession, vid: uuid.UUID, name_sent: str, en: str, res: _Result, actor: str) -> bool:
    """鎖列後重查（名稱沒變、英文名仍空）才寫；寫 `name_en` ＋ 側表（機器翻譯）＋稽核。"""
    v = (await session.execute(
        select(WorkVocabItem).where(WorkVocabItem.id == vid).with_for_update()
        .execution_options(populate_existing=True))).scalar_one_or_none()
    if v is None or v.deleted_at is not None or v.name_en is not None or normalize(v.name_zh) != normalize(name_sent):
        return False
    v.name_en = en
    by = "ai_service:" + ":".join(x for x in (res.model, res.prompt_version) if x)
    await i18n_service.upsert_review_state(
        session, entity_type=ENTITY_TYPE, scope_key=str(vid), field=FIELD, source="machine",
        source_text=v.name_zh, translated_by=by[:200], target_text=en, note=res.note)
    await log_audit(session, entity_type="vocab_item", entity_id=vid, action="name_en_machine_translate",
                    from_status=None, to_status=None, actor=actor,
                    payload={"name_zh": v.name_zh, "name_en": en, "model": res.model, "ref": res.run_ref})
    await session.flush()
    return True


async def _write_from_en(session: AsyncSession, vid: uuid.UUID, name_sent: str, zh: str | None, res: _Result,
                         actor: str) -> Translated | str:
    """名稱本身是英文：原文移到 `name_en`、記 `name_origin_lang='en'`；有中文譯文就寫進 `name_zh` 並標機器翻譯、待覆核。
    回傳結果或略過原因。同 SKU 同類候選重名（含並發時被唯一索引擋下）→ `zh_conflict`，不寫。"""
    from sqlalchemy.exc import IntegrityError

    v = (await session.execute(
        select(WorkVocabItem).where(WorkVocabItem.id == vid).with_for_update()
        .execution_options(populate_existing=True))).scalar_one_or_none()
    if v is None or v.deleted_at is not None or v.name_en is not None or normalize(v.name_zh) != normalize(name_sent):
        return "changed"
    original = clean_name(v.name_zh)
    if not original or original[0] in _FORMULA_START:
        return "invalid"  # 英文名欄會進 Excel／LB 匯出：公式開頭不搬
    if zh is not None and v.status == "candidate":
        dup = (await session.execute(select(WorkVocabItem.name_zh).where(
            WorkVocabItem.status == "candidate", WorkVocabItem.candidate_sku_id == v.candidate_sku_id,
            WorkVocabItem.kind == v.kind, WorkVocabItem.deleted_at.is_(None), WorkVocabItem.id != v.id))).scalars().all()
        if any(normalize(n) == normalize(zh) for n in dup):
            return "zh_conflict"
    by = "ai_service:" + ":".join(x for x in (res.model, res.prompt_version) if x)
    attrs = {**(v.attributes or {}), ORIGIN_KEY: "en"}
    if zh is not None:
        attrs[ZH_MACHINE_KEY] = {"from_en": original, "by": by[:200], "note": res.note}
    try:
        async with session.begin_nested():
            v.name_en = original
            if zh is not None:
                v.name_zh = zh
            v.attributes = attrs
            await session.flush()
    except IntegrityError:  # 另一個交易同時寫了同名候選（唯一索引）
        await session.refresh(v)
        return "zh_conflict"
    await log_audit(session, entity_type="vocab_item", entity_id=vid, action="name_zh_machine_translate",
                    from_status=None, to_status=None, actor=actor,
                    payload={"name_en": original, "name_zh": zh, "model": res.model, "ref": res.run_ref})
    await session.flush()
    return Translated(vid, original, zh)
