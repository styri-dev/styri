import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App, applyThemeEarly } from "./App";
import "./styles/index.css";

applyThemeEarly();
createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
