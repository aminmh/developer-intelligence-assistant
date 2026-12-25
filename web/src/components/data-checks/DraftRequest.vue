<script setup lang="ts">
import { ref } from 'vue';
import { Sparkles } from 'lucide-vue-next';

// Describes a problem in words. The text is kept while the model works and when it fails.
defineProps<{ table: string; busy: boolean; note: string }>();
const emit = defineEmits<{ draft: [description: string] }>();
const text = ref('');
</script>

<template>
  <form class="dc-form" aria-label="Draft a check" @submit.prevent="emit('draft', text.trim())">
    <label class="dc-field dc-wide">Describe what is wrong in {{ table }}
      <textarea v-model="text" class="sc-input dc-values" rows="3" maxlength="2000" placeholder="The total of some orders ignores the discount" aria-describedby="dc-draft-hint"></textarea>
    </label>
    <p id="dc-draft-hint" class="sc-hint sc-m0">The external model gets this text, the structure of the related tables, and the source and linked business rules that go with them. Do not paste values from rows.</p>
    <p v-if="note" class="dc-words" role="status">{{ note }}</p>
    <button type="submit" class="sc-btn" :disabled="busy || text.trim().length < 5"><Sparkles aria-hidden="true" />Draft a check</button>
  </form>
</template>
