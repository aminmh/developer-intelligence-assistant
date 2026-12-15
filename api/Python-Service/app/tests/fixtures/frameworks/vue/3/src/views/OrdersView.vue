<script setup lang="ts">
import { onMounted, ref } from 'vue'

const orders = ref<{ id: number; total: number }[]>([])

onMounted(async () => {
  const response = await fetch('/api/orders')
  orders.value = await response.json()
})
</script>

<template>
  <main>
    <h1>Orders</h1>
    <ul>
      <li v-for="order in orders" :key="order.id">#{{ order.id }}: {{ order.total }}</li>
    </ul>
  </main>
</template>
