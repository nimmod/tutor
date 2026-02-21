import { createApp } from "vue";
import App from "./App.vue";
import ProbeApp from "./ProbeApp.vue";
import "./styles.css";

const params = new URLSearchParams(window.location.search);
const uiMode = (params.get("ui") || "").trim().toLowerCase();
const RootComponent = uiMode === "probe" ? ProbeApp : App;

createApp(RootComponent).mount("#app");
