// 小訊息列（距離與設置區塊共用）
export type Msg = { kind: 'ok' | 'warn' | 'err'; text: string } | null
const MSG_CLS = { ok: 'bg-emerald-50 text-emerald-800', warn: 'bg-amber-50 text-amber-800', err: 'bg-red-50 text-red-700' }

export function MsgLine({ msg, id }: { msg: Msg; id: string }) {
  if (!msg) return null
  return <div role="status" data-testid={id} className={`text-sm rounded px-2 py-1 ${MSG_CLS[msg.kind]}`}>{msg.text}</div>
}

