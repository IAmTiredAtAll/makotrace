<template><div/></template>
<script>
import { ref } from 'vue'
import { pad } from './util'
export default {
  setup() {
    const count = ref(0)
    const inc = (state, step = 1) => {
      const next = state.value + step
      state.value = next
      const label = pad(next)
      return label
    }
    const run = (state) => {
      const label = inc(state, 1)
      return label
    }
    return { count, inc, run }
  }
}
</script>
