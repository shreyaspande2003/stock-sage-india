// DEPRECATED: alerts used to be driven by an LLM BUY/SELL verdict, which was never validated.
// This wrapper now runs the deterministic EOD scan for the symbols you pass (dry-run: nothing is logged).
//   node server/alertWorker.cjs TCS RELIANCE INFY      ->  same as: node server/jobs/eodScan.cjs --symbols TCS,RELIANCE,INFY --dry-run
const syms = process.argv.slice(2).filter(a => !a.startsWith('--'));
if (!syms.length) { console.error('Usage: node server/alertWorker.cjs TCS RELIANCE INFY   (or just run: npm run eod-scan)'); process.exit(1); }
process.argv.splice(2, process.argv.length - 2, '--symbols', syms.join(','), '--dry-run');
require('./jobs/eodScan.cjs');
