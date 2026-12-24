/**
 * ADR-046：工序關係（明確前置圖）純邏輯測試（不用 page／request；不需伺服器）。
 * 直接 import src/ 的純函式：環偵測、reach、group／atomic 建立規則、空位放置、重排、復原堆疊、與後端的轉換。
 */
import { test, expect } from '@playwright/test'
import {
  CW, RH, HH, PAD, MAX_KEY_NO, UNDO_LIMIT,
  addEdge, atomicKeys, atomicViolations, canon, cardHeight, cardsOf, cycleRows, depthOf, dissolveGroup, emptyModel,
  ensureLayout, fromApi, groupKeys, lineage, makeAtomic, makeGroup, membersOf, nextKey, nodeBoxes, placeFree,
  popUndo, predsOf, prune, pushUndo, rangeBetween, reach, removeEdge, removeFromAtomic, removeFromGroup,
  sourceGroups, stats, succsOf, tidy, toPutBody, wouldCycle, looseKey,
  type PModel, type Snapshot,
} from '../src/features/level-system/precedenceLogic'

const ids = (n: number): string[] => Array.from({ length: n }, (_, i) => `r${i + 1}`)
const model = (edges: Array<[string, string]> = [], groupOf: Record<string, string> = {}, atomicOf: Record<string, string> = {}): PModel =>
  ({ edges: edges.map(([pred, row]) => ({ pred, row })), groupOf, atomicOf })

test.describe('線：環與可達', () => {
  test('reach 沿著「先做完」的方向走；自己到自己算可達', () => {
    const m = model([['r1', 'r2'], ['r2', 'r3']])
    expect(reach(m, 'r1', 'r3')).toBe(true)
    expect(reach(m, 'r3', 'r1')).toBe(false)
    expect(reach(m, 'r2', 'r2')).toBe(true)
  })

  test('addEdge：自己連自己、重複、會成環都擋，其餘都收（多餘的線也收）', () => {
    let m = model([['r1', 'r2'], ['r2', 'r3']])
    expect(addEdge(m, 'r1', 'r1')).toEqual({ ok: false, reason: 'self' })
    expect(addEdge(m, 'r1', 'r2')).toEqual({ ok: false, reason: 'dup' })
    expect(addEdge(m, 'r3', 'r1')).toEqual({ ok: false, reason: 'cycle' })
    expect(wouldCycle(m, 'r3', 'r1')).toBe(true)
    // r1→r3 對 r1→r2→r3 是多餘的線：照收，不提示、不刪
    const r = addEdge(m, 'r1', 'r3')
    expect(r.ok).toBe(true)
    if (r.ok) m = r.model
    expect(m.edges).toHaveLength(3)
  })

  test('addEdge 不改動傳入的模型', () => {
    const m = model([['r1', 'r2']])
    const before = JSON.stringify(m)
    addEdge(m, 'r2', 'r3')
    removeEdge(m, 'r1', 'r2')
    expect(JSON.stringify(m)).toBe(before)
  })

  test('removeEdge 只刪指定那一條', () => {
    const m = removeEdge(model([['r1', 'r2'], ['r1', 'r3']]), 'r1', 'r2')
    expect(m.edges).toEqual([{ pred: 'r1', row: 'r3' }])
  })

  test('cycleRows：回環上的動作，不含環外的；沒有環回空', () => {
    expect(cycleRows(model([['r1', 'r2'], ['r2', 'r3']]))).toEqual([])
    const m = model([['r1', 'r2'], ['r2', 'r3'], ['r3', 'r2'], ['r3', 'r4']])
    expect(cycleRows(m).sort()).toEqual(['r2', 'r3'])
  })

  test('cycleRows 在長鏈上不會遞迴爆掉', () => {
    const n = 5000
    const edges: Array<[string, string]> = Array.from({ length: n - 1 }, (_, i) => [`x${i}`, `x${i + 1}`])
    expect(cycleRows(model(edges))).toEqual([])
    expect(cycleRows(model([...edges, [`x${n - 1}`, 'x0']])).length).toBe(n)
  })

  test('lineage：間接的前後動作；不含自己', () => {
    const m = model([['r1', 'r2'], ['r2', 'r3'], ['r3', 'r4'], ['r5', 'r3']])
    const l = lineage(m, 'r3')
    expect([...l.before].sort()).toEqual(['r1', 'r2', 'r5'])
    expect([...l.after]).toEqual(['r4'])
    expect(predsOf(m, 'r3').sort()).toEqual(['r2', 'r5'])
    expect(succsOf(m, 'r3')).toEqual(['r4'])
  })

  test('depthOf：最長路徑；環上的動作歸 0 不會卡住', () => {
    const m = model([['r1', 'r2'], ['r2', 'r3'], ['r1', 'r3']])
    expect(depthOf(m, ids(4))).toEqual({ r1: 0, r2: 1, r3: 2, r4: 0 })
    const c = model([['r1', 'r2'], ['r2', 'r1'], ['r2', 'r3']])
    expect(depthOf(c, ids(3)).r1).toBe(0)
  })

  test('canon：與線的順序無關，位置不算', () => {
    const a = model([['r1', 'r2'], ['r2', 'r3']], { r1: 'cub1' })
    const b = model([['r2', 'r3'], ['r1', 'r2']], { r1: 'cub1' })
    expect(canon(a)).toBe(canon(b))
    expect(canon(a)).not.toBe(canon(model([['r1', 'r2']], { r1: 'cub1' })))
  })
})

test.describe('group／atomic 建立規則', () => {
  test('nextKey 取最小的未用編號；8999 用完回 null', () => {
    expect(nextKey('cub', [])).toBe('cub1')
    expect(nextKey('cub', ['cub1', 'cub3'])).toBe('cub2')
    expect(nextKey('wcub', ['cub1'])).toBe('wcub1')
    const used = Array.from({ length: MAX_KEY_NO }, (_, i) => `cub${i + 1}`)
    expect(nextKey('cub', used)).toBeNull()
  })

  test('makeGroup：沒勾回 empty；勾了就全放進新 group，原本的 atomic 資格解除', () => {
    expect(makeGroup(emptyModel(), [])).toEqual({ ok: false, reason: 'empty' })
    const g1 = makeGroup(emptyModel(), ['r1', 'r2', 'r3'])
    expect(g1.ok && g1.key).toBe('cub1')
    if (!g1.ok) return
    const a = makeAtomic(g1.model, ['r1', 'r2'])
    if (!a.ok) throw new Error('atomic')
    // 把 r2 搬到新 group：它離開原 group，atomic 資格也解除（r1 仍留在原 atomic）
    const g2 = makeGroup(a.model, ['r2'])
    if (!g2.ok) throw new Error('g2')
    expect(g2.key).toBe('cub2')
    expect(g2.model.groupOf.r2).toBe('cub2')
    expect(g2.model.atomicOf.r2).toBeUndefined()
    expect(g2.model.atomicOf.r1).toBe('wcub1')
    expect(atomicViolations(g2.model)).toEqual([])
  })

  test('makeAtomic：至少 2 個、都要在 group、而且同一個 group', () => {
    const g = makeGroup(emptyModel(), ['r1', 'r2'])
    if (!g.ok) throw new Error('g')
    expect(makeAtomic(g.model, ['r1'])).toEqual({ ok: false, reason: 'too_few' })
    expect(makeAtomic(g.model, ['r1', 'r3'])).toEqual({ ok: false, reason: 'no_group' })
    const g2 = makeGroup(g.model, ['r3', 'r4'])
    if (!g2.ok) throw new Error('g2')
    expect(makeAtomic(g2.model, ['r1', 'r3'])).toEqual({ ok: false, reason: 'cross_group' })
    const ok = makeAtomic(g2.model, ['r3', 'r4'])
    expect(ok.ok && ok.key).toBe('wcub1')
    if (ok.ok) {
      expect(atomicKeys(ok.model)).toEqual(['wcub1'])
      expect(groupKeys(ok.model)).toEqual(['cub1', 'cub2'])
    }
  })

  test('removeFromGroup 一併移出 atomic；removeFromAtomic 只移 atomic；dissolveGroup 清掉整個 group', () => {
    const m = model([], { r1: 'cub1', r2: 'cub1', r3: 'cub1' }, { r1: 'wcub1', r2: 'wcub1' })
    expect(removeFromGroup(m, ['r1']).atomicOf.r1).toBeUndefined()
    expect(removeFromGroup(m, ['r1']).groupOf.r1).toBeUndefined()
    const a = removeFromAtomic(m, ['r1'])
    expect(a.groupOf.r1).toBe('cub1')
    expect(a.atomicOf.r1).toBeUndefined()
    const d = dissolveGroup(m, 'cub1')
    expect(d.groupOf).toEqual({})
    expect(d.atomicOf).toEqual({})
    expect(m.groupOf.r1).toBe('cub1')  // 不改傳入的
  })

  test('解散 group 不動線', () => {
    const m = model([['r1', 'r2']], { r1: 'cub1', r2: 'cub1' })
    expect(dissolveGroup(m, 'cub1').edges).toEqual(m.edges)
  })

  test('atomicViolations：成員跨 group 或沒有 group 都算違規', () => {
    expect(atomicViolations(model([], { r1: 'cub1', r2: 'cub2' }, { r1: 'wcub1', r2: 'wcub1' }))).toEqual(['wcub1'])
    expect(atomicViolations(model([], { r1: 'cub1' }, { r1: 'wcub1', r2: 'wcub1' }))).toEqual(['wcub1'])
    expect(atomicViolations(model([], { r1: 'cub1', r2: 'cub1' }, { r1: 'wcub1', r2: 'wcub1' }))).toEqual([])
  })

  test('membersOf：依列序，同一個 atomic 排在一起', () => {
    const m = model([], { r1: 'cub1', r2: 'cub1', r3: 'cub1', r4: 'cub1' }, { r1: 'wcub1', r3: 'wcub1' })
    expect(membersOf(m, ids(4), 'cub1')).toEqual(['r1', 'r3', 'r2', 'r4'])
  })

  test('prune 丟掉不存在的列', () => {
    const m = model([['r1', 'rX'], ['r1', 'r2']], { r1: 'cub1', rX: 'cub1' }, { rX: 'wcub1' })
    const p = prune(m, new Set(['r1', 'r2']))
    expect(p.edges).toEqual([{ pred: 'r1', row: 'r2' }])
    expect(p.groupOf).toEqual({ r1: 'cub1' })
    expect(p.atomicOf).toEqual({})
  })

  test('stats：線、group、atomic、沒有任何線的動作', () => {
    const m = model([['r1', 'r2']], { r1: 'cub1', r2: 'cub1' }, { r1: 'wcub1', r2: 'wcub1' })
    expect(stats(m, ids(4))).toEqual({ edges: 1, groups: 1, atomics: 1, isolated: 2, ungrouped: 2 })
  })
})

test.describe('位置：空位放置、重排', () => {
  const order = ids(6)
  const m = model([], { r1: 'cub1', r2: 'cub1', r3: 'cub1' })
  const cards = cardsOf(m, order)

  test('cardsOf：group 一張、沒有 group 的各一張，依第一個成員的列序', () => {
    expect(cards.map(c => c.key)).toEqual(['cub1', looseKey('r4'), looseKey('r5'), looseKey('r6')])
    expect(cardHeight(cards[0])).toBe(HH + 3 * RH + PAD * 2)
    expect(cardHeight(cards[1])).toBe(RH)
  })

  test('ensureLayout：已有位置的卡片完全不動；新卡片放在空的地方，不壓到別人', () => {
    const base = { cub1: { x: 0, y: 0 }, [looseKey('r4')]: { x: 0, y: 200 } }
    const out = ensureLayout(base, cards)
    expect(out.cub1).toEqual({ x: 0, y: 0 })
    expect(out[looseKey('r4')]).toEqual({ x: 0, y: 200 })
    const rect = (k: string) => ({ ...out[k], w: CW, h: cardHeight(cards.find(c => c.key === k)!) })
    const ks = Object.keys(out)
    for (const a of ks) for (const b of ks) {
      if (a >= b) continue
      const A = rect(a); const B = rect(b)
      const apart = A.x + A.w <= B.x || B.x + B.w <= A.x || A.y + A.h <= B.y || B.y + B.h <= A.y
      expect(apart, `${a} 與 ${b} 重疊`).toBe(true)
    }
  })

  test('ensureLayout：hint 的位置是空的就用 hint；被佔住就換地方；已不存在的卡片位置丟掉', () => {
    const base = { cub1: { x: 0, y: 0 }, stale: { x: 5, y: 5 } }
    const free = ensureLayout(base, cards, { [looseKey('r4')]: { x: 600, y: 0 } })
    expect(free[looseKey('r4')]).toEqual({ x: 600, y: 0 })
    expect('stale' in free).toBe(false)
    const taken = ensureLayout(base, cards, { [looseKey('r4')]: { x: 10, y: 10 } })
    expect(taken[looseKey('r4')]).not.toEqual({ x: 10, y: 10 })
  })

  test('placeFree：從左上角掃，第一個放得下的位置', () => {
    expect(placeFree([], RH)).toEqual({ x: 0, y: 0 })
    const p = placeFree([{ x: 0, y: 0, w: CW, h: 100 }], RH)
    expect(p.x === 0 ? p.y >= 100 : true).toBe(true)
    expect(placeFree([{ x: 0, y: 0, w: CW, h: 100 }], RH, { x: 400, y: 0 })).toEqual({ x: 400, y: 0 })
  })

  test('tidy：只排位置、一欄放不下就換下一欄、每張卡都有位置', () => {
    const many = cardsOf(emptyModel(), ids(40))
    const out = tidy(many, 600)
    expect(Object.keys(out)).toHaveLength(40)
    expect(new Set(Object.values(out).map(p => p.x)).size).toBeGreaterThan(1)
    expect(out[looseKey('r1')]).toEqual({ x: 0, y: 0 })
  })

  test('nodeBoxes：group 內的動作在方塊裡往下排，atomic 內縮；沒有 group 的就是卡片本身', () => {
    const mm = model([], { r1: 'cub1', r2: 'cub1' }, { r1: 'wcub1', r2: 'wcub1' })
    const cs = cardsOf(mm, ids(3))
    const lay = { cub1: { x: 100, y: 50 }, [looseKey('r3')]: { x: 400, y: 0 } }
    const b = nodeBoxes(mm, cs, lay)
    expect(b.get('r1')!.y).toBeLessThan(b.get('r2')!.y)
    expect(b.get('r1')!.w).toBe(CW - 16 - 16)
    expect(b.get('r3')).toEqual({ x: 400, y: 0, w: CW, h: RH, loose: true })
  })
})

test.describe('復原堆疊', () => {
  const snap = (n: number): Snapshot => ({ model: model([[`a${n}`, `b${n}`]]), layout: { k: { x: n, y: n } } })

  test('先進後出，空了回 null', () => {
    let st: Snapshot[] = []
    st = pushUndo(st, snap(1)); st = pushUndo(st, snap(2))
    const a = popUndo(st)
    expect(a.snap).toEqual(snap(2))
    const b = popUndo(a.stack)
    expect(b.snap).toEqual(snap(1))
    expect(popUndo(b.stack).snap).toBeNull()
  })

  test(`最多留 ${UNDO_LIMIT} 筆，丟最舊的`, () => {
    let st: Snapshot[] = []
    for (let i = 0; i < UNDO_LIMIT + 20; i++) st = pushUndo(st, snap(i))
    expect(st).toHaveLength(UNDO_LIMIT)
    expect(st[0]).toEqual(snap(20))
  })
})

test.describe('後端轉換', () => {
  test('fromApi：線方向（wi_row_id 要等 pred）、group、atomic；不在工時表的列丟掉', () => {
    const { model: m, droppedAtomics } = fromApi({
      mode: 'explicit', revision_no: 3,
      edges: [{ wi_row_id: 'r2', pred_wi_row_id: 'r1' }, { wi_row_id: 'r2', pred_wi_row_id: 'r1' }, { wi_row_id: 'rX', pred_wi_row_id: 'r1' }],
      groups: [{ key: 'cub1', members: ['r1', 'r2', 'rX'] }],
      atomics: [{ key: 'wcub1', group: 'cub1', members: ['r1', 'r2'] }],
    }, new Set(ids(3)))
    expect(m.edges).toEqual([{ pred: 'r1', row: 'r2' }])
    expect(m.groupOf).toEqual({ r1: 'cub1', r2: 'cub1' })
    expect(m.atomicOf).toEqual({ r1: 'wcub1', r2: 'wcub1' })
    expect(droppedAtomics).toBe(0)
  })

  test('fromApi：舊的排換算出來、成員只有部分在 group 或分散在不同 group 的 atomic 會被拆掉並計數', () => {
    const partial = fromApi({
      mode: 'level', revision_no: 1, edges: [],
      groups: [{ key: 'cub1', members: ['r1'] }],
      atomics: [{ key: 'wcub1', group: null, members: ['r1', 'r2'] }],   // 只有部分在 group
    }, new Set(ids(3)))
    const scattered = fromApi({
      mode: 'level', revision_no: 1, edges: [],
      groups: [{ key: 'cub1', members: ['r1'] }, { key: 'cub2', members: ['r3'] }],
      atomics: [{ key: 'wcub1', group: 'cub1', members: ['r1', 'r3'] }], // 分散在不同 group
    }, new Set(ids(3)))
    for (const x of [partial, scattered]) {
      expect(x.droppedAtomics).toBe(1)
      expect(x.autoGroups).toBe(0)
      expect(x.model.atomicOf).toEqual({})
      expect(atomicViolations(x.model)).toEqual([])
    }
    expect(partial.model.groupOf).toEqual({ r1: 'cub1' })
    expect(scattered.model.groupOf).toEqual({ r1: 'cub1', r3: 'cub2' })
  })

  test('fromApi：atomic 的成員都沒有 group → 自動建一個新 group（編號取未用最小值），不拆', () => {
    const { model: m, droppedAtomics, autoGroups } = fromApi({
      mode: 'level', revision_no: 1, edges: [],
      groups: [{ key: 'cub1', members: ['r1'] }],
      atomics: [{ key: 'wcub1', group: null, members: ['r2', 'r3'] }],
    }, new Set(ids(3)))
    expect(autoGroups).toBe(1)
    expect(droppedAtomics).toBe(0)
    expect(m.groupOf).toEqual({ r1: 'cub1', r2: 'cub2', r3: 'cub2' })
    expect(m.atomicOf).toEqual({ r2: 'wcub1', r3: 'wcub1' })
    expect(atomicViolations(m)).toEqual([])
  })

  test('toPutBody：整份取代的內容；成員依列序；atomic 帶它所在的 group；往返不變', () => {
    const m = model([['r1', 'r3'], ['r2', 'r3']], { r3: 'cub2', r1: 'cub1', r2: 'cub1' }, { r1: 'wcub1', r2: 'wcub1' })
    const body = toPutBody(m, ids(3), 7)
    expect(body.expected_revision_no).toBe(7)
    expect(body.edges).toEqual([{ wi_row_id: 'r3', pred_wi_row_id: 'r1' }, { wi_row_id: 'r3', pred_wi_row_id: 'r2' }])
    expect(body.groups).toEqual([{ key: 'cub1', members: ['r1', 'r2'] }, { key: 'cub2', members: ['r3'] }])
    expect(body.atomics).toEqual([{ key: 'wcub1', group: 'cub1', members: ['r1', 'r2'] }])
    const back = fromApi({ mode: 'explicit', revision_no: 8, edges: body.edges, groups: body.groups, atomics: body.atomics }, new Set(ids(3)))
    expect(canon(back.model)).toBe(canon(m))
  })
})

test.describe('左欄分組', () => {
  test('依原話（source_group_key）分組；沒有原話用作業名稱；再沒有各自一組', () => {
    const g = sourceGroups([
      { id: 'a', sourceGroupKey: 's1', sourceText: '拿起螺絲刀鎖螺絲' },
      { id: 'b', sourceGroupKey: 's1', sourceText: '拿起螺絲刀鎖螺絲' },
      { id: 'c', wiGroup: '上料' },
      { id: 'd', wiGroup: '上料' },
      { id: 'e' },
      { id: 'f' },
    ])
    expect(g.map(x => [x.title, x.ids])).toEqual([
      ['拿起螺絲刀鎖螺絲', ['a', 'b']], ['上料', ['c', 'd']], [null, ['e']], [null, ['f']],
    ])
  })

  test('同一句原話被別句隔開就是兩組（只合併連續的）', () => {
    const g = sourceGroups([{ id: 'a', sourceGroupKey: 'x' }, { id: 'b', sourceGroupKey: 'y' }, { id: 'c', sourceGroupKey: 'x' }])
    expect(g).toHaveLength(3)
  })

  test('rangeBetween：Shift 連選，兩個方向都行；找不到起點就只選自己', () => {
    const flat = ids(6)
    expect(rangeBetween(flat, 'r2', 'r4')).toEqual(['r2', 'r3', 'r4'])
    expect(rangeBetween(flat, 'r5', 'r3')).toEqual(['r3', 'r4', 'r5'])
    expect(rangeBetween(flat, 'zz', 'r3')).toEqual(['r3'])
  })
})
