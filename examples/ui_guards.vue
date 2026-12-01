<template><div>Offline guard acceptance fixture</div></template>

<script>
function target() { return 1; }
function run(flag, obj) {
  if (flag) { target(); }
  else { target(); }
  obj?.method();
}
</script>
