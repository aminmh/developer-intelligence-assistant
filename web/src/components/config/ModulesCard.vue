<script setup lang="ts">
/** Every module of this install, read-only (.archcore/modules/optional-modules.spec.md clause 9). */
import { computed, onMounted } from 'vue';
import { useModules } from '../../composables/useModules';
import { moduleRows } from '../../utils/modules';

const { modules, load } = useModules();
const rows = computed(() => moduleRows(modules.value ?? []));
const off = computed(() => rows.value.filter((row) => row.state === 'disabled').length);
onMounted(() => void load());
</script>

<template>
  <section class="st-section" aria-label="Modules">
    <div class="st-card br-card">
      <p>Whoever runs this install selects the modules with <code>DIA_MODULES</code> in <code>api/.env</code>, by name or as the bundles <code>developer</code>, <code>team</code> and <code>all</code>, and then recreates the API container. Without it, every module runs.</p>
      <p>Switching a module off keeps its data. It does not start fewer containers yet.</p>
    </div>

    <div class="st-card br-card">
      <p v-if="!modules" role="status">The list of modules could not be read, so the app shows every page. It is read again when you open another page.</p>
      <template v-else>
        <h3>{{ rows.length }} modules <span class="br-status" :data-on="!off">{{ off ? `${off} off` : 'All on' }}</span></h3>
        <div class="fu-table-wrap">
          <table class="fu-table mod-table">
            <thead><tr><th scope="col">Module</th><th scope="col">For</th><th scope="col">Status</th><th scope="col">Why, and what is missing</th></tr></thead>
            <tbody>
              <tr v-for="row in rows" :key="row.name" :data-module="row.name">
                <td><b>{{ row.title }}</b> <code>{{ row.name }}</code><small>{{ row.purpose }}</small><small v-if="row.requires.length">Also starts: {{ row.requires.join(', ') }}</small></td>
                <td>{{ row.audience }}</td>
                <td><span class="fu-status" :data-status="row.state === 'enabled' ? 'verified' : row.state === 'degraded' ? 'newer' : undefined">{{ row.status }}</span></td>
                <td>
                  <span v-if="row.reason">{{ row.reason }}</span>
                  <small v-for="setting in row.missing" :key="setting.title">{{ setting.title }}: {{ setting.reason }} Not available: {{ setting.features.join(', ') }}.</small>
                  <span v-if="!row.reason && !row.missing.length">—</span>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </template>
    </div>
  </section>
</template>
