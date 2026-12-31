import bcrypt from 'bcrypt'
import { prisma } from '../utils/prisma.js'
import { createHttpError } from '../utils/response.js'

const fields = { id: true, username: true, role: true, isEnabled: true, createdAt: true, updatedAt: true }
function role(value) {
  if (!['user', 'admin'].includes(value)) throw createHttpError(400, '用户角色非法', 'ADMIN_USER_ROLE_INVALID')
  return value
}
function enabled(value) {
  if (typeof value !== 'boolean') throw createHttpError(400, '启用状态必须为布尔值', 'ADMIN_USER_STATUS_INVALID')
  return value
}
function password(value) {
  if (typeof value !== 'string' || value.length < 6 || Buffer.byteLength(value, 'utf8') > 72) {
    throw createHttpError(400, '密码至少 6 位，且不超过 72 个 UTF-8 字节', 'ADMIN_USER_PASSWORD_INVALID')
  }
  return value
}
async function target(tx, id) {
  const user = await tx.user.findUnique({ where: { id } })
  if (!user) throw createHttpError(404, '目标用户不存在', 'ADMIN_USER_NOT_FOUND')
  return user
}
async function keepAdmin(tx, user, next) {
  if (user.role === 'admin' && user.isEnabled && (!next.isEnabled || next.role !== 'admin')) {
    if (!await tx.user.count({ where: { role: 'admin', isEnabled: true, id: { not: user.id } } })) {
      throw createHttpError(409, '必须至少保留一个启用中的管理员', 'ADMIN_LAST_ADMIN_REQUIRED')
    }
  }
}
export const listManagedUsers = () => prisma.user.findMany({ orderBy: [{ role: 'asc' }, { createdAt: 'desc' }], select: fields })
export async function createManagedUser({ username, password: secret, role: userRole = 'user', isEnabled = true }) {
  const name = typeof username === 'string' ? username.trim() : ''
  if (!/^[\p{L}\p{N}_@.-]{2,40}$/u.test(name)) throw createHttpError(400, '账号需为 2–40 位文字、数字或 _ @ . -', 'ADMIN_USER_USERNAME_INVALID')
  const data = { username: name, role: role(userRole), isEnabled: enabled(isEnabled), passwordHash: await bcrypt.hash(password(secret), 10) }
  try { return await prisma.user.create({ data, select: fields }) }
  catch (error) {
    if (error.code === 'P2002') throw createHttpError(409, '用户名已存在', 'ADMIN_USER_USERNAME_EXISTS')
    throw error
  }
}
export async function updateManagedUser(id, payload, actor) {
  const data = {}
  if (payload.password !== undefined) data.passwordHash = await bcrypt.hash(password(payload.password), 10)
  if (payload.role !== undefined) data.role = role(payload.role)
  if (payload.isEnabled !== undefined) data.isEnabled = enabled(payload.isEnabled)
  if (!Object.keys(data).length) throw createHttpError(400, '未提供可更新字段', 'ADMIN_USER_PATCH_EMPTY')
  return prisma.$transaction(async tx => {
    const user = await target(tx, id), next = { ...user, ...data }
    if (id === actor.id && (!next.isEnabled || next.role !== 'admin')) {
      throw createHttpError(409, '不能停用或降级自己的管理员账号', 'ADMIN_SELF_CHANGE_FORBIDDEN')
    }
    await keepAdmin(tx, user, next)
    return tx.user.update({ where: { id }, data: { ...data, authVersion: { increment: 1 } }, select: fields })
  })
}
export async function deleteManagedUser(id, actor) {
  if (id === actor.id) throw createHttpError(409, '管理员不能删除自己', 'ADMIN_SELF_DELETE_FORBIDDEN')
  const result = await prisma.$transaction(async tx => {
    const user = await target(tx, id)
    await keepAdmin(tx, user, { isEnabled: false })
    await tx.user.delete({ where: { id } })
    return { deletedUserId: id }
  })
  if (process.env.LOCAL_TEXT_AGENT === 'true' || process.env.LOCAL_AGENT_DB) {
    const { agentHub } = await import('../agentLocal/hub.js')
    agentHub.purge(id)
  }
  return result
}
export async function executeAdminCommand(command, user) {
  const normalizedCommand = String(command || '').trim()
  if (!normalizedCommand) throw createHttpError(400, '管理员命令不能为空', 'ADMIN_COMMAND_REQUIRED')
  return { command: normalizedCommand, accepted: true, result: `Mock command "${normalizedCommand}" accepted by ${user.username}.`, executedAt: new Date().toISOString() }
}
