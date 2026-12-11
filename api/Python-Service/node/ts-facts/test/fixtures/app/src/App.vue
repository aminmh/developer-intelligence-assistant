<template>
  <div>{{ title }}</div>
</template>

<script setup lang="ts">
import { OrderRepository } from "@/repo";
import { ref } from "vue";

const title = ref("x");

function boot(repo: OrderRepository) {
  repo.save(location.search);
  document.write(title.value);
  eval("1");
}
</script>
