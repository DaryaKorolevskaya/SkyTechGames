import React from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter, Link, Route, Routes } from "react-router-dom";
import { GamesList } from "./pages/GamesList";
import { GamePage } from "./pages/GamePage";
import "./styles.css";

function App() {
  return (
    <BrowserRouter>
      <header className="topbar">
        <div className="container topbar__inner">
          <Link to="/" className="logo">
            SkyTech <span>Games</span>
          </Link>
          <span className="topbar__hint">Новинки с Metacritic и резюме отзывов</span>
        </div>
      </header>
      <main className="container">
        <Routes>
          <Route path="/" element={<GamesList />} />
          <Route path="/games/:slug" element={<GamePage />} />
          <Route path="*" element={<p className="state">Страница не найдена</p>} />
        </Routes>
      </main>
    </BrowserRouter>
  );
}

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>,
);
