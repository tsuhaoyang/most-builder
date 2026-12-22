/**
 * 步驟 3 物件歸區的篩選與批量選取：純邏輯測試（不用 page；不需伺服器）。
 */
import { test, expect } from '@playwright/test'

import {
  applyMarquee, applyZoningFilter, blockedForZone, countByKind, passedDragThreshold, rangeBetween, rectFromPoints, rectsIntersect,
  selectAllIds,
} from '../src/features/wi-workbench/drafts/zoningSelect'

const O = (id: string, kind: string, zh: string, en: string | null = null, todo = false) => ({ vocab_item_id: id, kind, name_zh: zh, name_en: en, todo })
const OBJS = [
  O('a', 'part', '螺絲', 'Screw', true), O('b', 'part', '滑軌', 'Rail'), O('c', 'tool', '電動起子', 'Driver', true),
  O('d', 'place', '料盒', 'Bin', true), O('e', 'hand', '左手', 'Left hand'),
]
const isTodo = (o: { todo: boolean }) => o.todo
const ALL = new Set(['part', 'tool', 'place', 'hand', 'other'])

test('篩選：類別、只看要處理、名稱中英搜尋可疊加', () => {
  const ids = (kinds: Set<string>, onlyTodo = false, query = '') =>
    applyZoningFilter(OBJS, { kinds, onlyTodo, query }, isTodo).map(o => o.vocab_item_id)
  expect(ids(ALL)).toEqual(['a', 'b', 'c', 'd', 'e'])
  expect(ids(new Set(['part']))).toEqual(['a', 'b'])
  expect(ids(new Set())).toEqual([])
  expect(ids(ALL, true)).toEqual(['a', 'c', 'd'])
  expect(ids(ALL, false, '螺')).toEqual(['a'])
  expect(ids(ALL, false, 'RAIL')).toEqual(['b'])  // 英文不分大小寫
  expect(ids(new Set(['part', 'tool']), true, 'e')).toEqual(['a', 'c'])  // 'e'：Screw、Driver
  expect(ids(ALL, false, '  ')).toHaveLength(5)  // 空白搜尋＝不篩
})

test('類別數量：看「只看要處理」與搜尋，不看類別本身', () => {
  expect(countByKind(OBJS, { onlyTodo: false, query: '' }, isTodo)).toEqual({ part: 2, tool: 1, place: 1, hand: 1, other: 0 })
  expect(countByKind(OBJS, { onlyTodo: true, query: '' }, isTodo)).toEqual({ part: 1, tool: 1, place: 1, hand: 0, other: 0 })
  expect(countByKind(OBJS, { onlyTodo: false, query: 'screw' }, isTodo)).toEqual({ part: 1, tool: 0, place: 0, hand: 0, other: 0 })
})

test('Shift 連選：兩端含、不分先後、端點不在清單就退回單選', () => {
  const order = ['a', 'b', 'c', 'd', 'e']
  expect(rangeBetween(order, 'b', 'd')).toEqual(['b', 'c', 'd'])
  expect(rangeBetween(order, 'd', 'b')).toEqual(['b', 'c', 'd'])
  expect(rangeBetween(order, 'c', 'c')).toEqual(['c'])
  expect(rangeBetween(order, null, 'c')).toEqual(['c'])
  expect(rangeBetween(order, 'x', 'c')).toEqual(['c'])  // 上次點的被篩掉了
  expect(rangeBetween(order, 'a', 'x')).toEqual([])
  // 只在「目前看得到的」順序裡找：被篩掉的 c 不會被選到
  expect(rangeBetween(['a', 'b', 'd', 'e'], 'b', 'e')).toEqual(['b', 'd', 'e'])
})

test('矩形：任何方向拖都一樣、碰到才算（含貼邊）、零面積不算', () => {
  expect(rectFromPoints(10, 50, 4, 20)).toEqual({ left: 4, top: 20, right: 10, bottom: 50 })
  const box = rectFromPoints(0, 0, 100, 100)
  expect(rectsIntersect(box, { left: 50, top: 50, right: 200, bottom: 60 })).toBe(true)  // 只碰到一角也算
  expect(rectsIntersect(box, { left: 100, top: 0, right: 150, bottom: 10 })).toBe(true)  // 貼邊
  expect(rectsIntersect(box, { left: 101, top: 0, right: 150, bottom: 10 })).toBe(false)
  expect(rectsIntersect(box, { left: 10, top: 10, right: 10, bottom: 10 })).toBe(false)  // 看不見的（例：收起來的）
})

test('拖拉門檻 4px；框選結果加入或取消勾選且不改原集合', () => {
  expect(passedDragThreshold(3, 0)).toBe(false)
  expect(passedDragThreshold(4, 0)).toBe(false)
  expect(passedDragThreshold(3, 3)).toBe(true)
  const picked = new Set(['a', 'b'])
  expect([...applyMarquee(picked, ['b', 'c'], 'add')].sort()).toEqual(['a', 'b', 'c'])
  expect([...applyMarquee(picked, ['b', 'c'], 'remove')]).toEqual(['a'])
  expect([...picked]).toEqual(['a', 'b'])
})

test('放區前檢查：零件只能拿料區、工具只能工具區、地點任何區、手都不行', () => {
  const names = (zone: string) => blockedForZone(OBJS, zone).map(o => o.vocab_item_id)
  expect(names('pick')).toEqual(['c', 'e'])
  expect(names('tool')).toEqual(['a', 'b', 'e'])
  expect(names('fixture')).toEqual(['a', 'b', 'c', 'e'])
})

test('未知類別歸「其他」；全選不含手', () => {
  const objs = [...OBJS, O('f', 'weird', '怪東西', 'Odd')]
  expect(countByKind(objs, { onlyTodo: false, query: '' }, isTodo).other).toBe(1)
  expect(applyZoningFilter(objs, { kinds: new Set(['other']), onlyTodo: false, query: '' }, isTodo).map(o => o.vocab_item_id)).toEqual(['f'])
  expect(applyZoningFilter(objs, { kinds: new Set(['part']), onlyTodo: false, query: '' }, isTodo)).toHaveLength(2)
  expect(selectAllIds(objs)).toEqual(['a', 'b', 'c', 'd', 'f'])
})
