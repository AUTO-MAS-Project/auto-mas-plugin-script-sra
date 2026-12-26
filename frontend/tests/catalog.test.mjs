import assert from 'node:assert/strict'
import { test } from 'node:test'
import { effectScope, nextTick, ref } from 'vue'
import { useCatalog } from '../src/useCatalog.js'

function setup(t) {
  const target = ref({ scriptId: 'first' })
  const pending = []
  const scope = effectScope()
  t.after(() => scope.stop())
  const source = scope.run(() => useCatalog(() => ({
    target: target.value,
    request: (method, path, params) => new Promise(resolve => {
      pending.push({ method, path, params, resolve })
    }),
  })))
  return { source, pending, target }
}

function response(name) {
  return { ok: true, data: { code: 200, data: { [name]: {} }, strategies: [name] } }
}

test('切换托管后，较晚返回的旧关卡和攻略不能覆盖新目录', async t => {
  const { source, pending, target } = setup(t)
  target.value = { scriptId: 'second' }
  await nextTick()
  const [old, current] = pending
  assert.deepEqual(current.params, { script_id: 'second', refresh: false })
  current.resolve(response('second'))
  await nextTick()
  old.resolve(response('first'))
  await nextTick()
  assert.deepEqual(source.groups, { second: {} })
  assert.deepEqual(source.strategies, ['second'])
  assert.equal(source.loading, false)
})

test('手动刷新失败时保留已有列表并提示数据可能过期', async t => {
  const { source, pending } = setup(t)
  pending[0].resolve(response('saved'))
  await nextTick()
  const refresh = source.load(true)
  assert.equal(pending[1].params.refresh, true)
  pending[1].resolve({ ok: false })
  await refresh
  assert.deepEqual(source.groups, { saved: {} })
  assert.deepEqual(source.strategies, ['saved'])
  assert.equal(source.notice, 'stale')
})
