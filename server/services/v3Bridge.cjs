// Express BFF bridge delegating all /api/v3 analytics exclusively to the Python StockSage 2 engine.
const fs = require('fs');
const path = require('path');
const { spawn } = require('child_process');
const { handleV3LiveFallback } = require('./v3LiveFallback.cjs');

const REPO_ROOT = path.resolve(__dirname, '../..');

function resolvePythonExecutable() {
  const winVenv = path.join(REPO_ROOT, '.venv', 'Scripts', 'python.exe');
  if (fs.existsSync(winVenv)) return winVenv;
  const nixVenv = path.join(REPO_ROOT, '.venv', 'bin', 'python');
  if (fs.existsSync(nixVenv)) return nixVenv;
  return null;
}

function emptyFailClosedEnvelope(action, reason) {
  const emptyPayloads = {
    overview: {
      market_pulse: {
        nifty50: null,
        nifty500: null,
        india_vix: null,
        india_vix_status: 'UNAVAILABLE',
        breadth_pct: null,
        regime: { trend_state: 'UNKNOWN', exposure_E: 0, rule_explanation: reason },
      },
      what_changed: [],
      shortlist: [],
      excluded_summary: { total: 0, eligible: 0 },
      portfolio_watch: { nav: 0, cash: 0, equity_value: 0, invested_pct: 0, drawdown_pct: 0, unrealised_pnl: 0, realised_pnl: 0, positions_count: 0, holdings: [], nav_history: [] },
      action_centre: [],
      operations: { chain_valid: true, chain_length: 0, unread_alerts: 0 },
    },
    regime: { current: { trend_state: 'UNKNOWN', exposure_E: 0, rule_explanation: reason }, history: [] },
    discover: { items: [], total: 0, page: 1, page_size: 50 },
    stock_detail: { found: false },
    event_study: { found: false, limitations: reason },
    intelligence: { events: [], global_transmission: [] },
    portfolio_summary: { nav: 0, cash: 0, equity_value: 0, invested_pct: 0, drawdown_pct: 0, unrealised_pnl: 0, realised_pnl: 0, positions_count: 0, holdings: [], nav_history: [] },
    strategies: { hypotheses: [], grid_size: 144, trials: [], total_trials: 0, gates: {}, sleeves: [] },
    system_health: { lake_counts: { bars_raw: 0, corp_actions: 0, index_levels: 0, raw_archives: 0 }, chain: { valid: true, length: 0, latest_chain_hash: '0'.repeat(64) }, runs: [] },
    alerts: { alerts: [] },
    notes_list: { notes: [] },
  };
  return {
    as_of: null,
    status: 'UNAVAILABLE',
    data_quality: {
      state: 'NO_TRADE',
      checks: [{ name: 'python_engine_bridge', passed: false, message: reason, flagged_symbols: [] }],
    },
    payload: emptyPayloads[action] || {},
    provenance: {
      run_id: 'bff-unavailable',
      code_commit: process.env.RENDER_GIT_COMMIT ? String(process.env.RENDER_GIT_COMMIT).slice(0, 8) : 'hosted',
      config_hash: 'unavailable',
      data_hash: 'unavailable',
    },
  };
}

function callPythonV3(action, args = {}) {
  return new Promise((resolve) => {
    const finish = async (res) => {
      if (!res || res.status === 'UNAVAILABLE') {
        const liveRes = await handleV3LiveFallback(action, args);
        if (liveRes) {
          resolve(liveRes);
          return;
        }
      }
      resolve(res);
    };

    const pyExe = resolvePythonExecutable();
    if (!pyExe) {
      finish(
        emptyFailClosedEnvelope(
          action,
          'Local Python engine (.venv) not present on this runtime. Run locally (`uv run stocksage backfill`) for full EOD data; fail-closed NO_TRADE active.'
        )
      );
      return;
    }

    const child = spawn(pyExe, ['-m', 'stocksage.v3', action, REPO_ROOT], {
      cwd: REPO_ROOT,
      env: { ...process.env, PYTHONPATH: path.join(REPO_ROOT, 'src') },
      windowsHide: true,
    });

    let stdout = '';
    let stderr = '';
    const timer = setTimeout(() => {
      child.kill();
      finish(emptyFailClosedEnvelope(action, `Python bridge timed out for ${action}.`));
    }, 30000);

    child.stdout.on('data', (chunk) => {
      stdout += chunk.toString('utf8');
    });
    child.stderr.on('data', (chunk) => {
      stderr += chunk.toString('utf8');
    });
    child.on('error', (err) => {
      clearTimeout(timer);
      finish(emptyFailClosedEnvelope(action, `Python bridge unavailable: ${err.message}`));
    });
    child.on('close', (code) => {
      clearTimeout(timer);
      if (code !== 0 || !stdout.trim()) {
        finish(emptyFailClosedEnvelope(action, stderr.trim() || `Python exited with code ${code}`));
        return;
      }
      try {
        finish(JSON.parse(stdout));
      } catch (err) {
        finish(emptyFailClosedEnvelope(action, `Invalid JSON from Python bridge: ${err.message}`));
      }
    });

    child.stdin.write(JSON.stringify(args || {}));
    child.stdin.end();
  });
}

module.exports = { callPythonV3, emptyFailClosedEnvelope };
