<script setup>
import { useI18n } from 'vue-i18n'
import { computed, ref } from 'vue'
import PowerStages from './PowerStages.vue'
import WeeklyOptions from './WeeklyOptions.vue'
import { useCatalog } from './useCatalog'
import './tasks.css'

const props = defineProps({ panel: { type: Object, required: true } })
const source = useCatalog(() => props.panel)
const tasks = [
  { id: 'power', field: 'power', options: ['use_assistant', 'build_target', 'double_event'] },
  {
    id: 'rewards',
    field: 'rewards',
    options: ['assignments', 'training', 'mail', 'honor', 'odyssey', 'profile'],
  },
  { id: 'echo', field: 'echo_day', weekly: true },
  { id: 'cosmic', field: 'cosmic_day', weekly: true },
]
const current = ref(tasks[0])
const active = computed(() => enabled(current.value))
const values = computed(() => props.panel.values.value)
const locked = computed(() => props.panel.locked.value || props.panel.busy.value)
const done = computed(() => values.value.progress?.[current.value.id + '_done'])
const { t: translate, locale } = useI18n()
const t = key => translate('plugins.sra_adapter.' + key)
const label = field => t('config.schedule.' + field + '.label')
const title = task => (task.weekly ? t('tasks.' + task.id) : label(task.field))
const days = computed(() =>
  ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun'].map(value => {
    const name = t('config.schedule.echo_day.options.' + value)
    return { value, name, label: locale.value.startsWith('en') ? name.slice(0, 3) : name }
  })
)
const lastDay = {}
function enabled(task) {
  const value = values.value.schedule?.[task.field]
  return task.weekly ? Boolean(value && value !== 'off') : Boolean(value)
}
async function save(field, value) {
  if (locked.value) return
  const panel = props.panel
  const result = await panel.saveConfig(
    [{ group: 'schedule', field, value }],
    panel.editPhase ?? 'commit'
  )
  if (!result.ok) panel.notify('error', result.message || t('tasks.error'))
}
function toggle(task, on) {
  current.value = task
  if (!task.weekly) return save(task.field, on)
  if (!on) lastDay[task.id] = values.value.schedule[task.field]
  return save(task.field, on ? (lastDay[task.id] ?? 'mon') : 'off')
}
</script>

<template>
  <div class="sra-tasks">
    <div class="sra-list">
      <template v-for="(task, index) in tasks" :key="task.id">
        <div v-if="index === 0 || task.weekly !== tasks[index - 1]?.weekly" class="sra-kind">
          {{ t(task.weekly ? 'tasks.weekly' : 'tasks.daily') }}
        </div>
        <div class="sra-row" :class="{ selected: current.id === task.id }">
          <button type="button" :aria-pressed="current.id === task.id" @click="current = task">
            {{ title(task) }}
          </button>
          <a-switch
            size="small"
            :aria-label="title(task)"
            :disabled="locked"
            :checked="enabled(task)"
            @change="toggle(task, $event)"
          />
        </div>
      </template>
    </div>
    <div class="sra-detail" :class="{ muted: !active }" :aria-disabled="!active">
      <div :inert="!active || undefined">
        <PowerStages
          v-if="current.id === 'power'"
          :key="panel.target.userId"
          :source="source"
          :weekly-echo="values.schedule.echo_day !== 'off'"
          :active="active"
          :locked="locked"
          :value="values.schedule.power_stages"
          @change="save('power_stages', $event)"
        />
        <div v-else-if="current.weekly" class="sra-week-header">
          <strong>{{ title(current) }}</strong>
          <a-tag :color="done ? 'success' : 'default'">
            {{ t(done ? 'tasks.done' : 'tasks.pending') }}
          </a-tag>
          <a-button
            v-if="done"
            type="link"
            size="small"
            :disabled="locked"
            @click="panel.runAction('progress', 'reset_' + current.id)"
          >
            {{ t('tasks.reset') }}
          </a-button>
        </div>
        <strong v-else>{{ title(current) }}</strong>
        <div :class="{ 'sra-week': current.weekly }">
          <template v-if="current.weekly">
            <span>{{ t('tasks.day') }}</span>
            <div>
              <a-radio-group
                button-style="solid"
                :aria-label="t('tasks.day')"
                :disabled="locked"
                :value="active ? values.schedule[current.field] : (lastDay[current.id] ?? 'mon')"
                @change="save(current.field, $event.target.value)"
              >
                <a-radio-button
                  v-for="day in days"
                  :key="day.value"
                  :value="day.value"
                  :title="day.name"
                >
                  {{ day.label }}
                </a-radio-button>
              </a-radio-group>
              <p>{{ t('config.schedule.' + current.field + '.tip') }}</p>
            </div>
            <WeeklyOptions
              :task="current.id"
              :source="source"
              :settings="values.schedule"
              :locked="locked"
              @change="save"
            />
          </template>
          <div
            v-if="current.options"
            class="sra-options"
            :class="{ inline: current.id === 'power' }"
          >
            <a-checkbox
              v-for="field in current.options"
              :key="field"
              :checked="values.schedule[field]"
              :disabled="locked"
              @change="save(field, $event.target.checked)"
            >
              {{ label(field) }}
            </a-checkbox>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>
