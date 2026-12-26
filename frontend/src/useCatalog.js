import { reactive, watch } from 'vue'

// 一个账号面板只读一次目录，三个玩法共享刷新结果。
export function useCatalog(panel) {
  const source = reactive({ groups: {}, strategies: [], notice: '', loading: false, load })
  let request = 0
  async function load(refresh = false) {
    const id = ++request
    source.loading = true
    source.notice = ''
    try {
      const { ok, data } = await panel().request('POST', '/stages', {
        script_id: panel().target.scriptId,
        refresh,
      })
      if (id !== request) return
      if (!ok || data?.code !== 200) throw new Error()
      source.groups = data.data
      source.strategies = data.strategies ?? []
      if (data.stale) source.notice = 'stale'
    } catch {
      if (id === request)
        source.notice = Object.keys(source.groups).length ? 'stale' : 'unavailable'
    } finally {
      if (id === request) source.loading = false
    }
  }
  watch(
    () => panel().target.scriptId,
    () => {
      source.groups = {}
      source.strategies = []
      load()
    },
    { immediate: true }
  )
  return source
}
