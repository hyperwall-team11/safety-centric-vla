import { useEffect } from "react";
import { Link, NavLink, Outlet, useLocation, useNavigate } from "react-router-dom";
import { api } from "../api/client";
import { usePolling } from "../hooks/usePolling";
import { useStateStream } from "../hooks/useStateStream";
import { CriticalBanner } from "./CriticalBanner";
import { AuthControl } from "./AuthControl";

const MENU = [
  { to: "/", label: "대시보드", end: true },
  { to: "/proposals", label: "행동 제안" },
  { to: "/hazards", label: "위험" },
  { to: "/site", label: "현장·작업 요청" },
  { to: "/estop", label: "비상정지" },
  { to: "/logs", label: "판단 이력" },
];

export function Layout() {
  const location = useLocation();
  const navigate = useNavigate();
  const isPlant = location.pathname === "/site/plant";
  const health = usePolling(api.health, 5000, false);
  const stream = useStateStream();
  // WebSocket이 끊기거나 다시 붙으면 Backend 상태를 바로 확인한다(5초 주기를 기다리지 않음).
  const refreshHealth = health.refresh;
  useEffect(() => { refreshHealth(); }, [stream.connected, refreshHealth]);
  return (
    <div className="app">
      <header className="topbar">
        <div className="topbar-context">
          <Link className="brand" to="/" aria-label="Aster Control 대시보드">
            <span className="brand-mark" aria-hidden="true" />
            <span className="brand-name"><strong>Aster Control</strong><small>창고 운영 콘솔</small></span>
          </Link>
          <div className="topbar-site">
            <select aria-label="현장 선택" value={isPlant ? "plant" : "warehouse"} onChange={(event) => {
              navigate(event.target.value === "plant" ? "/site/plant" : "/site");
            }}>
              <option value="warehouse">창고 현장</option>
              <option value="plant">공장 현장</option>
            </select>
          </div>
        </div>
        <nav className="topnav" aria-label="주요 메뉴">
          {MENU.map((m) => <NavLink key={m.to} to={m.to} end={m.end}>{m.label}</NavLink>)}
        </nav>
        <div className="topbar-state">
          <div className="system-state" data-state={health.error ? "down" : health.data ? "up" : "pending"}>
            <span className="system-dot" />
            <span>{health.error ? "연결 안 됨" : health.data ? "창고 백엔드 연결" : "확인 중"}</span>
            {health.data && !health.error && <span className="sync-mode">{stream.connected ? "실시간" : "주기 조회"}</span>}
          </div>
          <AuthControl />
        </div>
      </header>
      <main className="content">
        <CriticalBanner />
        <Outlet />
      </main>
    </div>
  );
}
