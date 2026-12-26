<script setup>
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { ReloadOutlined } from '@ant-design/icons-vue'
import { resolvePluginPopupContainer } from '@auto-mas/controls'

const props = defineProps({
  task: { type: String, required: true },
  settings: { type: Object, required: true },
  source: { type: Object, required: true },
  locked: Boolean,
})
const emit = defineEmits(['change'])
const { t: translate } = useI18n()
const t = key => translate('plugins.sra_adapter.' + key)
const label = field => t('config.schedule.' + field + '.label')
const unit = field => t('user.config.schedule.' + field + '.unit')
const modes = {
  divergent_mode: ['single', 'full'],
  currency_mode: ['standard', 'overclock'],
  currency_difficulty: ['lowest', 'highest', 'current'],
}
const games = [
  {
    key: 'divergent',
    fields: ['divergent_mode'],
    flags: ['divergent_technique', 'divergent_limit'],
  },
  { key: 'currency', fields: ['currency_mode', 'currency_difficulty'], flags: ['currency_limit'] },
]
function options(field) {
  return modes[field].map(value => ({
    value,
    label: t('config.schedule.' + field + '.options.' + value),
  }))
}
const echo = computed(() => props.source.groups.echo_of_war)
const levels = computed(() =>
  (echo.value?.levels ?? []).map(level => ({
    value: level.id,
    label: [level.name, level.result].filter(Boolean).join(' · '),
  }))
)
const selected = computed(() => JSON.parse(props.settings.echo_stage || '{}'))
const strategies = computed(() =>
  props.source.strategies.map(item => ({
    value: item.file,
    label: item.title || item.file,
  }))
)
const strategy = computed(() => JSON.parse(props.settings.currency_strategy || '{}'))
function chooseLevel(id) {
  const group = echo.value
  const level = group.levels.find(item => item.id === id)
  emit('change', 'echo_stage', JSON.stringify({ id, name: level.name, category: group.name }))
}
function chooseStrategy(file) {
  const index = props.source.strategies.findIndex(item => item.file === file)
  emit('change', 'currency_strategy', JSON.stringify({ file, index }))
}
function notice(items, value) {
  if (props.source.loading) return ''
  if (props.source.notice) return t('stages.' + props.source.notice)
  if (!items.length) return t('weekly.empty')
  if (value != null && !items.some(item => item.value === value)) return t('weekly.missing')
  return ''
}
</script>

<template>
  <template v-if="task === 'echo'">
    <span>{{ label('echo_stage') }}</span>
    <div class="sra-week-fields">
      <div class="sra-week-pick">
        <a-select
          show-search
          option-filter-prop="label"
          :aria-label="label('echo_stage')"
          :get-popup-container="resolvePluginPopupContainer"
          :placeholder="t('weekly.chooseStage')"
          :value="levels.some(item => item.value === selected.id) ? selected.id : selected.name"
          :disabled="locked || !levels.length"
          :options="levels"
          @change="chooseLevel"
        />
        <a-button
          type="text"
          :loading="source.loading"
          :disabled="locked"
          @click="source.load(true)"
        >
          <template #icon><ReloadOutlined /></template>{{ t('stages.refresh') }}
        </a-button>
      </div>
      <p v-if="notice(levels, selected.id)" role="status">{{ notice(levels, selected.id) }}</p>
    </div>
    <span>{{ label('echo_count') }}</span>
    <div class="sra-week-controls">
      <a-radio-group
        button-style="solid"
        :aria-label="label('echo_count')"
        :value="settings.echo_count"
        :disabled="locked"
        @change="emit('change', 'echo_count', $event.target.value)"
      >
        <a-radio-button v-for="n in Math.min(3, echo?.max_count ?? 3)" :key="n" :value="n"
          >{{ n }} {{ unit('echo_count') }}</a-radio-button
        >
      </a-radio-group>
      <a-checkbox
        :checked="settings.echo_assistant"
        :disabled="locked"
        @change="emit('change', 'echo_assistant', $event.target.checked)"
        >{{ label('echo_assistant') }}</a-checkbox
      >
    </div>
  </template>
  <template v-else>
    <template v-for="game in games" :key="game.key">
      <span
        ><a-checkbox
          :checked="settings[game.key]"
          :disabled="locked"
          @change="emit('change', game.key, $event.target.checked)"
          >{{ label(game.key) }}</a-checkbox
        ></span
      >
      <div
        class="sra-week-fields"
        :class="{ 'is-off': !settings[game.key] }"
        :inert="!settings[game.key] || undefined"
      >
        <div class="sra-week-controls">
          <a-select
            v-for="field in game.fields"
            :key="field"
            :aria-label="label(field)"
            :get-popup-container="resolvePluginPopupContainer"
            :value="settings[field]"
            :options="options(field)"
            :disabled="locked"
            @change="value => emit('change', field, value)"
          />
          <a-input-number
            :aria-label="label(game.key + '_runs')"
            :min="1"
            :max="99999"
            :precision="0"
            :addon-after="unit(game.key + '_runs')"
            :value="settings[game.key + '_runs']"
            :disabled="locked"
            @change="value => value && emit('change', game.key + '_runs', value)"
          />
        </div>
        <template v-if="game.key === 'currency'">
          <div class="sra-week-pick">
            <a-select
              show-search
              option-filter-prop="label"
              :aria-label="label('currency_strategy')"
              :get-popup-container="resolvePluginPopupContainer"
              :placeholder="t('weekly.chooseStrategy')"
              :value="strategy.file"
              :disabled="locked || !strategies.length"
              :options="strategies"
              @change="chooseStrategy"
            />
            <a-button
              type="text"
              :loading="source.loading"
              :disabled="locked"
              @click="source.load(true)"
            >
              <template #icon><ReloadOutlined /></template>{{ t('weekly.refresh') }}
            </a-button>
          </div>
          <p v-if="notice(strategies, strategy.file)" role="status">
            {{ notice(strategies, strategy.file) }}
          </p>
        </template>
        <div class="sra-week-options">
          <a-checkbox
            v-for="field in game.flags"
            :key="field"
            :disabled="locked"
            :checked="settings[field]"
            @change="emit('change', field, $event.target.checked)"
            >{{ label(field) }}</a-checkbox
          >
        </div>
      </div>
    </template>
  </template>
</template>
