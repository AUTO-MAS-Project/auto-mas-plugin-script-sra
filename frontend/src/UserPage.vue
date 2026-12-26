<script setup>
import { useI18n } from 'vue-i18n'
import { usePanel } from '@auto-mas/host'
import { DeclarativeGroup, GameBindingBlock, NotifyBlock } from '@auto-mas/blocks'
import { SectionCard } from '@auto-mas/ui'
import TaskOverrides from './TaskOverrides.vue'

const props = defineProps({ panel: { type: Object, required: true } })
const { t } = useI18n()
const panel = usePanel(props.panel, { checkpoint: true })
</script>

<template>
  <a-form :model="panel.values.value" layout="vertical" class="config-form">
    <DeclarativeGroup :panel="panel" :groups="['info']" />
    <GameBindingBlock :panel="panel" />
    <SectionCard
      v-if="panel.values.value.info?.if_quick_config"
      variant="plain"
      :title="t('plugins.sra_adapter.config.schedule.label')"
    >
      <TaskOverrides :panel="panel" />
    </SectionCard>
    <NotifyBlock :panel="panel" />
  </a-form>
</template>
