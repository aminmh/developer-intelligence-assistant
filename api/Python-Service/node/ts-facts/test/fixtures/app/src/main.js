import App from "./App.vue";
export function start() {
  const el = document.getElementById("app");
  el.innerHTML = document.cookie;
  return App;
}
