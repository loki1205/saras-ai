import { StrictMode, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import Upcoming from "./pages/Upcoming.jsx";
import Live from "./pages/Live.jsx";
import Update from "./pages/Update.jsx";
import Notes from "./pages/Notes.jsx";
import Voice from "./pages/Voice.jsx";
import Briefings from "./pages/Briefings.jsx";
import Settings from "./pages/Settings.jsx";
import "./style.css";

const PAGES = [
  ["upcoming", "Upcoming", Upcoming],
  ["live", "Live", Live],
  ["update", "Update", Update],
  ["notes", "Notes", Notes],
  ["voice", "Voice", Voice],
  ["briefings", "Briefings", Briefings],
  ["settings", "Settings", Settings],
];

const current = () => (window.location.hash.replace(/^#\/?/, "") || "upcoming").split("/")[0];

function App() {
  const [page, setPage] = useState(current());
  useEffect(() => {
    const on = () => setPage(current());
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);
  const Page = (PAGES.find(([id]) => id === page) || PAGES[0])[2];
  return (
    <>
      <header>
        <strong>Saras</strong>
        <nav>
          {PAGES.map(([id, label]) => (
            <a key={id} href={`#/${id}`} className={id === page ? "on" : ""}>
              {label}
            </a>
          ))}
        </nav>
      </header>
      <main>
        <Page />
      </main>
    </>
  );
}

createRoot(document.getElementById("root")).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
