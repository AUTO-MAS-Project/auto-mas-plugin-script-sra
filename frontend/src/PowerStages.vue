<script setup>
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import {
  ArrowDownOutlined,
  ArrowUpOutlined,
  DeleteOutlined,
  PlusOutlined,
  ReloadOutlined,
} from '@ant-design/icons-vue'
import { resolvePluginPopupContainer } from '@auto-mas/controls'

const props = defineProps({
  source: { type: Object, required: true },
  weeklyEcho: Boolean,
  value: String,
  active: Boolean,
  locked: Boolean,
})
const emit = defineEmits(['change'])
const { t: translate } = useI18n()
const t = (key, args) => translate('plugins.sra_adapter.stages.' + key, args)
const adding = ref(false)
const types = computed(() =>
  Object.entries(props.source.groups)
    .filter(([key]) => !props.weeklyEcho || key !== 'echo_of_war')
    .map(([value, group]) => ({ value, label: group.name }))
)
/** @typedef {{id?: string, name?: string, level?: number, levelName?: string, count?: number, runtimes?: number, autoDetect?: boolean}} Stage */
/** @type {import('vue').ComputedRef<Stage[]>} */
const stages = computed(() => JSON.parse(props.value || '[]'))
const rows = computed(() => {
  const items = adding.value ? [...stages.value, {}] : stages.value
  return items.map(row => {
    const group = props.source.groups[row.id]
    const options =
      group?.levels.map(level => ({
        value: level.id,
        label: level.name,
        search: level.name + ' ' + level.result,
      })) ?? []
    const level = group?.levels.find(item => item.id === row.level)
    return { row, group, level, options }
  })
})
function save(next) {
  if (props.active && !props.locked) emit('change', JSON.stringify(next))
}
function update(index, patch) {
  const next = [...stages.value]
  next[index] = { ...next[index], ...patch }
  save(next)
}
function selectType(index, id) {
  const group = props.source.groups[id]
  const level = group.levels[0]
  adding.value = false
  update(index, {
    id,
    name: group.name,
    level: level.id,
    levelName: level.name,
    count: 1,
    runtimes: 1,
    autoDetect: false,
  })
}
function selectLevel(index, row, id) {
  const group = props.source.groups[row.id]
  const level = group.levels.find(item => item.id === id)
  update(index, { name: group.name, level: id, levelName: level.name })
}
function move(index, offset) {
  if (index === stages.value.length) {
    adding.value = false
    return
  }
  const next = [...stages.value]
  const [item] = next.splice(index, 1)
  if (offset) next.splice(index + offset, 0, item)
  save(next)
}
function description(group, level) {
  if (props.weeklyEcho && group === props.source.groups.echo_of_war) return t('weeklyEcho')
  if (!level) return props.source.loading ? '' : t('missing')
  return [t('cost', { count: group.cost }), level.result].filter(Boolean).join('　·　')
}
</script>

<template>
  <div class="sra-stages">
    <div class="sra-head">
      <strong>{{ t('title') }}</strong>
      <a-button
        type="text"
        size="small"
        :loading="source.loading"
        :disabled="locked"
        @click="source.load(true)"
      >
        <template #icon><ReloadOutlined /></template>{{ t('refresh') }}
      </a-button>
      <a-button
        type="primary"
        size="small"
        :disabled="locked || !types.length || adding"
        @click="adding = true"
      >
        <template #icon><PlusOutlined /></template>{{ t('add') }}
      </a-button>
    </div>
    <p v-if="source.notice || !rows.length" role="status">
      {{ t(source.notice || (source.loading ? 'loading' : 'empty')) }}
    </p>
    <div v-if="rows.length" class="sra-grid sra-columns">
      <span></span><span>{{ t('type') }}</span
      ><span>{{ t('level') }}</span> <span>{{ t('auto') }}</span
      ><span>{{ t('count') }}</span
      ><span>{{ t('rounds') }}</span>
    </div>
    <div v-for="({ row, group, level, options }, i) in rows" :key="i" class="sra-entry">
      <div class="sra-grid">
        <span class="sra-index">{{ i + 1 }}</span>
        <a-select
          :aria-label="t('type')"
          :placeholder="t('type')"
          :disabled="locked || !types.length"
          :options="types"
          :value="group ? row.id : row.name"
          :get-popup-container="resolvePluginPopupContainer"
          @change="selectType(i, $event)"
        />
        <a-select
          show-search
          :aria-label="t('level')"
          :placeholder="t('level')"
          :disabled="locked || !group"
          :options="options"
          :value="level ? row.level : row.levelName"
          option-filter-prop="search"
          :get-popup-container="resolvePluginPopupContainer"
          @change="selectLevel(i, row, $event)"
        />
        <span class="sra-auto" :data-label="t('auto')">
          <a-switch
            size="small"
            :aria-label="t('auto')"
            :title="t('autoTip')"
            :checked="row.autoDetect"
            :disabled="locked || !row.id"
            @change="update(i, { autoDetect: $event })"
          />
        </span>
        <label v-for="key in ['count', 'runtimes']" :key="key" class="sra-number">
          <span>{{ t(key === 'count' ? 'count' : 'rounds') }}</span>
          <a-input-number
            :aria-label="t(key === 'count' ? 'count' : 'rounds')"
            :min="1"
            :precision="0"
            :max="key === 'count' ? group?.max_count : 99"
            :value="row.autoDetect ? null : row[key]"
            placeholder="—"
            :disabled="locked || row.autoDetect || !row.id"
            @change="value => value && update(i, { [key]: value })"
          />
        </label>
        <div class="sra-actions">
          <a-button
            v-for="(name, j) in ['up', 'down', 'remove']"
            :key="name"
            type="text"
            size="small"
            :aria-label="t(name)"
            :title="t(name)"
            :disabled="
              locked || (j === 0 && (!i || !row.id)) || (j === 1 && i >= stages.length - 1)
            "
            @click="move(i, [-1, 1, 0][j])"
          >
            <template #icon
              ><component :is="[ArrowUpOutlined, ArrowDownOutlined, DeleteOutlined][j]"
            /></template>
          </a-button>
        </div>
      </div>
      <small v-if="row.id">{{ description(group, level) }}</small>
    </div>
  </div>
</template>
