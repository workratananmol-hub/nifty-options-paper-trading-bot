"""FastAPI surface for PAPER ONLY NIFTY options research system."""

from __future__ import annotations

import threading
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

import pandas as pd
from fastapi import FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse

from src.backtest.engine import (
    BACKTEST_SCHEMA_HELP,
    evaluate_strategies,
    make_synthetic_options_df,
    validate_options_frame,
    BacktestDataError,
)
from src.config import PROJECT_ROOT, ConfigError, fixture_isolated_settings, load_settings
from src.data.fixtures import ensure_fixture_files
from src.data.market_context import build_market_context
from src.engine.paper_engine import PaperEngine
from src.strategies import build_registry

APP_VERSION = "1.1.0"

_engine_thread: threading.Thread | None = None
_engine_thread_lock = threading.Lock()


@lru_cache(maxsize=1)
def get_engine() -> PaperEngine:
    settings = load_settings()
    ensure_fixture_files()
    return PaperEngine(settings=settings)


def _cors_origins(settings) -> list[str]:
    raw = (settings.cors_origins or "").strip()
    if not raw:
        return ["http://127.0.0.1:8000", "http://localhost:8000"]
    return [o.strip() for o in raw.split(",") if o.strip()]


def _require_mutate_access(
    request: Request,
    settings,
    *,
    x_admin_key: str | None = None,
) -> None:
    """Mutating endpoints: localhost or optional ADMIN_API_KEY (never logged/stored)."""
    if settings.admin_api_key:
        if not x_admin_key or x_admin_key != settings.admin_api_key:
            raise HTTPException(status_code=401, detail="admin key required")
        return
    client = request.client.host if request.client else ""
    if client not in {"127.0.0.1", "::1", "localhost", "testclient"}:
        raise HTTPException(
            status_code=403,
            detail="mutating endpoints restricted to localhost (or set ADMIN_API_KEY)",
        )


def _safe_backtest_path(csv_path: str, settings) -> Path:
    """Restrict CSV input to configured project data directory (no arbitrary FS access)."""
    base = Path(settings.backtest_data_dir).resolve()
    # Also allow output/backtests under project root
    allowed_roots = {
        base,
        (PROJECT_ROOT / "data").resolve(),
        (PROJECT_ROOT / "output" / "backtests").resolve(),
    }
    candidate = Path(csv_path)
    if not candidate.is_absolute():
        # resolve relative to backtest data dir only
        candidate = (base / candidate).resolve()
    else:
        candidate = candidate.resolve()
    ok = any(candidate == root or root in candidate.parents for root in allowed_roots)
    if not ok:
        raise HTTPException(
            400,
            "csv_path must be under project data/ or output/backtests/ (or BACKTEST_DATA_DIR)",
        )
    if not candidate.exists():
        raise HTTPException(404, "csv not found in allowed data directory")
    if candidate.suffix.lower() not in {".csv", ".tsv"}:
        raise HTTPException(400, "only .csv/.tsv allowed")
    return candidate


def _start_background_engine_once(settings) -> bool:
    """Start exactly one background paper engine loop if RUN_ENGINE_IN_API=true."""
    global _engine_thread
    if not settings.run_engine_in_api:
        return False
    with _engine_thread_lock:
        if _engine_thread is not None and _engine_thread.is_alive():
            return False
        eng = get_engine()

        def _loop() -> None:
            eng.run_forever()

        t = threading.Thread(target=_loop, name="paper-engine", daemon=True)
        t.start()
        _engine_thread = t
        return True


def create_app() -> FastAPI:
    try:
        settings = load_settings()
    except ConfigError:
        raise

    app = FastAPI(
        title="NIFTY Paper Options Research",
        version=APP_VERSION,
        description="PAPER ONLY — never places real broker orders.",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_cors_origins(settings),
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["*"],
    )

    @app.on_event("startup")
    def _startup() -> None:
        # Documented single unattended path: RUN_ENGINE_IN_API=true starts one loop.
        _start_background_engine_once(settings)

    @app.get("/", response_class=HTMLResponse)
    def root() -> str:
        return DASHBOARD_HTML

    @app.get("/health")
    def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "mode": "PAPER ONLY",
            "trading_mode": settings.trading_mode,
            "python_compatible": "3.14",
            "version": APP_VERSION,
        }

    @app.get("/api/status")
    def api_status() -> dict[str, Any]:
        eng = get_engine()
        st = eng.status()
        st["timestamp"] = datetime.utcnow().isoformat() + "Z"
        st["version"] = APP_VERSION
        st["engine_thread_alive"] = bool(
            _engine_thread is not None and _engine_thread.is_alive()
        )
        st["run_engine_in_api"] = bool(settings.run_engine_in_api)
        return st

    @app.get("/api/context")
    def api_context() -> dict[str, Any]:
        eng = get_engine()
        ctx = build_market_context(
            eng.source,
            use_global=bool(eng.settings.use_global_context)
            and not eng.settings.use_fixtures,
            event_risk=bool(eng.settings.event_risk) if not eng.settings.use_fixtures else None,
            event_risk_note=eng.settings.event_risk_note or "",
        )
        return ctx.to_dict()

    @app.get("/api/strategies")
    def api_strategies() -> dict[str, Any]:
        reg = build_registry()
        return {"mode": "PAPER ONLY", "strategies": [s.explain() for s in reg.all()]}

    @app.get("/api/position")
    def api_position() -> dict[str, Any]:
        eng = get_engine()
        pos = eng.journal.get_open_position()
        return {"mode": "PAPER ONLY", "position": pos.to_dict() if pos else None}

    @app.get("/api/trades")
    def api_trades(limit: int = Query(50, ge=1, le=500)) -> dict[str, Any]:
        eng = get_engine()
        trades = eng.journal.list_trades()
        # list_trades is chronological; return newest first for UI
        trades = list(reversed(trades))[:limit]
        return {"mode": "PAPER ONLY", "count": len(trades), "trades": [t.to_dict() for t in trades]}

    @app.get("/api/pnl")
    def api_pnl() -> dict[str, Any]:
        eng = get_engine()
        trades = eng.journal.list_trades()
        net = sum(t.pnl for t in trades)
        return {
            "mode": "PAPER ONLY",
            "starting_capital": eng.settings.risk.starting_capital,
            "realized_pnl": net,
            "risk": eng.risk.state.to_dict_with_limits(eng.settings.risk.max_daily_loss_pct),
            "trade_count": len(trades),
            "note": "Fixture PnL is not live performance evidence.",
        }

    @app.post("/api/kill-switch")
    def api_kill_switch(
        request: Request,
        active: bool = True,
        x_admin_key: str | None = Header(default=None, alias="X-Admin-Key"),
    ) -> dict[str, Any]:
        _require_mutate_access(request, settings, x_admin_key=x_admin_key)
        eng = get_engine()
        eng.set_kill_switch(active)
        return {"mode": "PAPER ONLY", "kill_switch": active}

    @app.post("/api/fixture-cycle")
    def api_fixture_cycle(
        request: Request,
        x_admin_key: str | None = Header(default=None, alias="X-Admin-Key"),
    ) -> dict[str, Any]:
        if not settings.enable_test_endpoints:
            raise HTTPException(
                403,
                "fixture-cycle disabled; set ENABLE_TEST_ENDPOINTS=true for local demos only",
            )
        _require_mutate_access(request, settings, x_admin_key=x_admin_key)
        ensure_fixture_files()
        # Completely isolated storage — never touches live paper journal paths
        demo_settings = fixture_isolated_settings(
            load_settings(override={"use_fixtures": True})
        )
        eng = PaperEngine(settings=demo_settings)
        out = eng.run_fixture_demo()
        return {
            "mode": "PAPER ONLY",
            "result": out,
            "isolated": True,
            "note": "Fixture demo uses isolated storage; PnL is not live evidence.",
        }

    @app.post("/api/backtest")
    def api_backtest(
        request: Request,
        csv_path: str | None = None,
        rows: int = Query(300, ge=50, le=5000),
        x_admin_key: str | None = Header(default=None, alias="X-Admin-Key"),
    ) -> dict[str, Any]:
        """Evidence-safe options backtest.

        Without ``csv_path``: labelled synthetic smoke only — never declares a winner.
        With CSV: requires full option-quote schema (see schema field in response).
        """
        _require_mutate_access(request, settings, x_admin_key=x_admin_key)
        if csv_path:
            path = _safe_backtest_path(csv_path, settings)
            try:
                df = pd.read_csv(path)
                df.columns = [str(c).lower().strip() for c in df.columns]
                validate_options_frame(df)
            except BacktestDataError as exc:
                raise HTTPException(
                    400,
                    detail={"error": str(exc), "schema": BACKTEST_SCHEMA_HELP},
                ) from exc
            result = evaluate_strategies(df, data_label="research")
            label = "research"
        else:
            # Synthetic smoke mechanics check — ineligible for winner selection
            df = make_synthetic_options_df(n=rows)
            result = evaluate_strategies(df, data_label="synthetic_smoke")
            label = "synthetic_smoke"
            # Hard guarantee: never a winner on smoke path
            if result.get("selection", {}).get("winner") is not None:
                result["selection"] = {
                    "winner": None,
                    "reason": "synthetic_smoke_ineligible_for_winner",
                    "data_label": label,
                }
        return {
            "mode": "PAPER ONLY",
            "data_label": label,
            "schema": BACKTEST_SCHEMA_HELP,
            "evaluation": result,
            "evidence_note": (
                "Synthetic smoke is mechanics-only and never declares a winner. "
                "Research CSVs require executable CE/PE quotes and quantity; "
                "heuristic scores are not probabilities."
            ),
        }

    @app.get("/strategies")
    def legacy_strategies() -> dict[str, Any]:
        return api_strategies()

    return app


app = create_app()


DASHBOARD_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>NIFTY Paper Options — PAPER ONLY</title>
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body { font-family: 'Segoe UI', sans-serif; background: #0f1117; color: #e2e8f0; min-height: 100vh; }
  header { background: #1a1d2e; border-bottom: 1px solid #2d3748; padding: 16px 32px; display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
  header h1 { font-size: 1.15rem; font-weight: 600; }
  .banner { background: #742a2a; color: #fed7d7; font-weight: 700; letter-spacing: .04em; padding: 6px 12px; border-radius: 6px; font-size: .75rem; }
  .dot { width: 10px; height: 10px; border-radius: 50%; background: #48bb78; animation: pulse 2s infinite; }
  @keyframes pulse { 0%,100%{opacity:1} 50%{opacity:.4} }
  .grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 16px; padding: 24px 32px; }
  .card { background: #1a1d2e; border: 1px solid #2d3748; border-radius: 10px; padding: 18px; }
  .card h3 { font-size: .7rem; color: #718096; text-transform: uppercase; letter-spacing: .05em; margin-bottom: 8px; }
  .card .val { font-size: 1.25rem; font-weight: 700; color: #63b3ed; }
  .section { padding: 0 32px 32px; }
  .section h2 { font-size: 1rem; font-weight: 600; margin-bottom: 12px; color: #a0aec0; }
  table { width: 100%; border-collapse: collapse; background: #1a1d2e; border-radius: 10px; overflow: hidden; }
  th { background: #2d3748; color: #a0aec0; font-size: .7rem; text-transform: uppercase; padding: 10px 12px; text-align: left; }
  td { padding: 10px 12px; border-top: 1px solid #2d3748; font-size: .8rem; }
  .btn { background: #3182ce; color: #fff; border: none; padding: 8px 14px; border-radius: 6px; cursor: pointer; font-size: .8rem; margin-right: 8px; }
  .btn:hover { background: #2b6cb0; }
  .btn-danger { background: #c53030; }
  #log { margin-top: 12px; background: #1a1d2e; border: 1px solid #2d3748; border-radius: 10px; padding: 14px; font-family: ui-monospace, monospace; font-size: .75rem; white-space: pre-wrap; max-height: 280px; overflow: auto; }
  .pos { color: #48bb78; } .neg { color: #fc8181; }
</style>
</head>
<body>
<header>
  <div class="dot"></div>
  <h1>NIFTY 50 Options Research Desk</h1>
  <span class="banner">PAPER ONLY — NO LIVE ORDERS</span>
  <span style="margin-left:auto;font-size:.8rem;color:#718096" id="ts"></span>
</header>

<div class="grid">
  <div class="card"><h3>Mode</h3><div class="val" style="color:#f6ad55">PAPER ONLY</div></div>
  <div class="card"><h3>Capital</h3><div class="val" id="capital">—</div></div>
  <div class="card"><h3>Realized P&amp;L</h3><div class="val" id="rpnl">—</div></div>
  <div class="card"><h3>Day P&amp;L</h3><div class="val" id="dpnl">—</div></div>
  <div class="card"><h3>Open Position</h3><div class="val" id="pos" style="font-size:1rem">—</div></div>
  <div class="card"><h3>Kill Switch</h3><div class="val" id="kill">—</div></div>
  <div class="card"><h3>Session</h3><div class="val" id="session" style="font-size:1rem">—</div></div>
  <div class="card"><h3>Heartbeat</h3><div class="val" id="hb" style="font-size:0.85rem">—</div></div>
</div>

<div class="section">
  <h2>Actions</h2>
  <button class="btn" onclick="refresh()">Refresh</button>
  <button class="btn" onclick="fixtureCycle()">Run Fixture Cycle (if enabled)</button>
  <button class="btn btn-danger" onclick="kill(true)">Activate Kill Switch</button>
  <button class="btn" onclick="kill(false)">Clear Kill Switch</button>
  <div id="log">Loading…</div>
</div>

<div class="section">
  <h2>Latest Signal</h2>
  <div id="signal" class="card" style="font-family:monospace;font-size:.75rem;white-space:pre-wrap">—</div>
</div>

<div class="section">
  <h2>Recent Paper Trades</h2>
  <table>
    <thead><tr><th>ID</th><th>Symbol</th><th>Dir</th><th>Entry</th><th>Exit</th><th>PnL</th><th>Reason</th></tr></thead>
    <tbody id="trades"></tbody>
  </table>
</div>

<script>
async function refresh() {
  document.getElementById('ts').textContent = new Date().toLocaleString();
  const st = await (await fetch('/api/status')).json();
  const risk = st.risk || {};
  const hb = st.heartbeat || {};
  document.getElementById('capital').textContent = '₹' + Number(risk.starting_capital||0).toLocaleString();
  const rp = Number(risk.realized_pnl||0);
  const dp = Number(risk.day_realized_pnl||0);
  const rpEl = document.getElementById('rpnl');
  const dpEl = document.getElementById('dpnl');
  rpEl.textContent = '₹' + rp.toFixed(2);
  dpEl.textContent = '₹' + dp.toFixed(2);
  rpEl.className = 'val ' + (rp>=0?'pos':'neg');
  dpEl.className = 'val ' + (dp>=0?'pos':'neg');
  document.getElementById('pos').textContent = st.open_position ? st.open_position.symbol : 'FLAT';
  document.getElementById('kill').textContent = st.kill_switch ? 'ON' : 'OFF';
  document.getElementById('kill').style.color = st.kill_switch ? '#fc8181' : '#48bb78';
  document.getElementById('session').textContent = st.session || '—';
  document.getElementById('hb').textContent = (hb.data_source||'—') + ' / ' + (hb.last_cycle_error||'ok');
  document.getElementById('signal').textContent = JSON.stringify(st.latest_signal || {note:'none yet'}, null, 2);
  document.getElementById('log').textContent = JSON.stringify({mode: st.mode, strategy: st.strategy, fixtures: st.fixtures, closed_trades: st.closed_trades, heartbeat: hb}, null, 2);

  const tr = await (await fetch('/api/trades?limit=15')).json();
  const body = document.getElementById('trades');
  body.innerHTML = '';
  (tr.trades||[]).forEach(t => {
    const row = document.createElement('tr');
    row.innerHTML = `<td>${t.trade_id}</td><td>${t.symbol}</td><td>${t.direction}</td><td>${Number(t.entry_price).toFixed(2)}</td><td>${Number(t.exit_price).toFixed(2)}</td><td class="${t.pnl>=0?'pos':'neg'}">${Number(t.pnl).toFixed(2)}</td><td>${t.exit_reason}</td>`;
    body.appendChild(row);
  });
}
async function fixtureCycle() {
  document.getElementById('log').textContent = 'Running fixture cycle…';
  const r = await fetch('/api/fixture-cycle', {method:'POST'});
  const body = await r.json();
  document.getElementById('log').textContent = JSON.stringify(body, null, 2);
  await refresh();
}
async function kill(active) {
  await fetch('/api/kill-switch?active=' + active, {method:'POST'});
  await refresh();
}
refresh();
setInterval(refresh, 15000);
</script>
</body>
</html>
"""
