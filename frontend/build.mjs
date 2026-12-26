import { resolve } from 'node:path'
import vue from '@vitejs/plugin-vue'
import { build } from 'vite'

const globals = {
  vue: '__AUTO_MAS_HOST__.vue',
  '@ant-design/icons-vue': '__AUTO_MAS_HOST__.icons',
  '@auto-mas/controls': '__AUTO_MAS_HOST__.controls',
  '@auto-mas/host': '__AUTO_MAS_HOST__.host',
  '@auto-mas/ui': '__AUTO_MAS_HOST__.ui',
  '@auto-mas/blocks': '__AUTO_MAS_HOST__.blocks',
  'vue-i18n': '__AUTO_MAS_HOST__.vueI18n',
}

await build({
  configFile: false,
  root: import.meta.dirname,
  plugins: [vue()],
  build: {
    outDir: resolve(import.meta.dirname, '../src/sra_adapter/ui'),
    emptyOutDir: false,
    lib: {
      entry: resolve(import.meta.dirname, 'src/UserPage.vue'),
      name: '__AUTO_MAS_PLUGIN_MODULE__',
      formats: ['iife'],
      fileName: () => 'user.js',
      cssFileName: 'user',
    },
    rolldownOptions: {
      external: Object.keys(globals),
      output: { exports: 'default', globals },
    },
  },
})
