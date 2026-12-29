// 使用者管理的角色單選：後端存的是角色陣列（viewer＝空陣列；ROLE_ORDER 由低到高 viewer<analyst<approver<admin）。
export const ROLE_CHOICES = ['viewer', 'analyst', 'approver', 'admin'] as const
export type RoleChoice = (typeof ROLE_CHOICES)[number]

/** 陣列轉成單選：取最高角色；空陣列或只有 viewer 或不認得的值＝viewer。 */
export function highestRole(roles: readonly string[]): RoleChoice {
  let best = 0
  for (const r of roles) {
    const i = ROLE_CHOICES.indexOf(r as RoleChoice)
    if (i > best) best = i
  }
  return ROLE_CHOICES[best]
}

/** 單選轉成送給後端的陣列：viewer＝空陣列，其他只送自己一個。 */
export function rolesFor(choice: RoleChoice): string[] {
  return choice === 'viewer' ? [] : [choice]
}
