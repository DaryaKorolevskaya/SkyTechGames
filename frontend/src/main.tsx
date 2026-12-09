import React from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter, HashRouter, Link, NavLink, Route, Routes } from "react-router-dom";
import { STATIC } from "./api";
import { GamesList } from "./pages/GamesList";
import { GamePage } from "./pages/GamePage";
import { MonitorPage } from "./pages/MonitorPage";
import "./styles.css";

// GitHub Pages не умеет отдавать index.html на любой путь, поэтому там адреса вида /#/games/slug.
const Router = STATIC ? HashRouter : BrowserRouter;

function App() {
  return (
    <Router>
      <header className="topbar">
        <div className="container topbar__inner">
          <Link to="/" className="logo">
            SkyTech <span>Games</span>
          </Link>
          <span className="topbar__hint">Новинки с Metacritic и резюме отзывов</span>
          <nav className="topbar__nav">
            <NavLink to="/" end>Игры</NavLink>
            <NavLink to="/monitor">Мониторинг</NavLink>
          </nav>
        </div>
      </header>
      <main className="container">
        <Routes>
          <Route path="/" element={<GamesList />} />
          <Route path="/games/:slug" element={<GamePage />} />
          <Route path="/monitor" element={<MonitorPage />} />
          <Route path="*" element={<p className="state">Страница не найдена</p>} />
        </Routes>
      </main>
    </Router>
  );
}

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>,
);
