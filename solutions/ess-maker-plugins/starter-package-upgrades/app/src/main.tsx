import { App } from "@modelcontextprotocol/ext-apps";
import { createRoot } from "react-dom/client";
import { flushSync } from "react-dom";
import { ReviewApp } from "./components/ReviewApp";
import { HostController } from "./host/controller";
import { ERROR_MESSAGES } from "./model/constants";
import { ReviewStore } from "./model/store";

const root = document.getElementById("app");
const announcer = document.getElementById("announcer");
if (!root || !announcer) throw new Error(ERROR_MESSAGES.host_elements_missing);

const app = new App(
  { name: "Starter package upgrade review", version: "1.0.0" },
  { availableDisplayModes: ["inline", "fullscreen"] },
  { autoResize: false },
);
const reactRoot = createRoot(root);
const store = new ReviewStore(app, message => {
  announcer.textContent = "";
  window.setTimeout(() => { announcer.textContent = message; }, 50);
});
const host = new HostController(app, root, store, () => reactRoot.unmount());
flushSync(() => reactRoot.render(<ReviewApp store={store} host={host} announcer={announcer} />));
void host.start();
