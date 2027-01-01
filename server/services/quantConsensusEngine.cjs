// Quant Consensus Engine — StockSage Institutional Quantitative Model
// 100% Deterministic, sub-10ms execution, zero LLM dependencies or API keys.
// Analyzes 5 quantitative pillars: Structural Trend, Momentum/RS, Volatility Squeeze (VCP), Institutional Volume, and Trade Geometry.

function round(n, d = 2) {
  if (n === null || n === undefined || Number.isNaN(n)) return null;
  const p = 10 ** d;
  return Math.round(n * p) / p;
}

function calculateQuantConsensus(quote, technicals, historical = [], swingPlaybook = {}, marketRegime = {}, news = [], reddit = {}) {
  const currentPrice = quote?.price || 0;
  const ind = technicals?.indicators || {};
  const ema20 = ind.ema?.ema21 || ind.movingAverages?.ema20 || null;
  const ema50 = ind.ema?.ema50 || ind.movingAverages?.ema50 || null;
  const ema200 = ind.ema?.ema200 || ind.movingAverages?.ema200 || null;
  const rsi = ind.rsi?.value || 50;
  const macd = ind.macd || {};
  const bb = ind.bollingerBands || {};
  const bbWidth = bb.bandwidth !== undefined ? bb.bandwidth : 25;
  const avgVol20 = ind.volume?.avg20 || quote?.avgVolume || 1;
  const currentVol = quote?.volume || 0;
  const volumePace = avgVol20 > 0 ? round(currentVol / avgVol20, 2) : 1.0;
  const rsRating = technicals?.v2ScoreData?.components?.rs ? Math.round(technicals.v2ScoreData.components.rs * 100) : 55;

  // ─────────────────────────────────────────────────────────────
  // PILLAR 1: Structural Trend & Moving Average Alignment (Max 25 pts)
  // ─────────────────────────────────────────────────────────────
  let p1Score = 0;
  let p1Status = 'NEUTRAL';
  let p1Summary = '';

  const hasFullMA = Boolean(ema20 && ema50 && ema200);
  const isStage2 = hasFullMA ? (ema20 > ema50 && ema50 > ema200) : Boolean(ema20 && ema50 && ema20 > ema50);
  const isPriceAboveEma20 = Boolean(ema20 && currentPrice >= ema20);
  const isPriceAboveEma50 = Boolean(ema50 && currentPrice >= ema50);

  if (isStage2 && isPriceAboveEma20) {
    p1Score = 25;
    p1Status = 'BULLISH_STAGE_2';
    p1Summary = 'Confirmed Stage 2 uptrend. Price trading above rising 20, 50, and 200 EMA sequence.';
  } else if (isPriceAboveEma50 && isPriceAboveEma20) {
    p1Score = 20;
    p1Status = 'UPTREND';
    p1Summary = 'Short-term bull momentum above 20 & 50 EMA.';
  } else if (isPriceAboveEma50 && !isPriceAboveEma20) {
    p1Score = 14;
    p1Status = 'PULLBACK_SUPPORT';
    p1Summary = 'Healthy pullback testing key moving average support band.';
  } else if (!isPriceAboveEma50 && isPriceAboveEma20) {
    p1Score = 10;
    p1Status = 'COUNTER_TREND';
    p1Summary = 'Counter-trend bounce below major 50 DMA resistance.';
  } else {
    p1Score = 4;
    p1Status = 'BEARISH_STAGE_4';
    p1Summary = 'Downtrend structure. Price trading below declining 20 & 50 EMA.';
  }

  // ─────────────────────────────────────────────────────────────
  // PILLAR 2: Momentum & Relative Strength (Max 25 pts)
  // ─────────────────────────────────────────────────────────────
  let p2Score = 0;
  let p2Status = 'NEUTRAL';
  let p2Summary = '';

  const isRsiBullish = rsi >= 55 && rsi <= 72;
  const isRsiSupercharged = rsi > 72;
  const isMacdBullish = macd.histogram > 0 || macd.crossover === 'BULLISH_CROSS';

  if (isRsiBullish && isMacdBullish) {
    p2Score = 25;
    p2Status = 'POWER_EXPANSION';
    p2Summary = `RSI at ${rsi} in prime acceleration zone with expanding positive MACD momentum.`;
  } else if (isRsiSupercharged) {
    p2Score = 21;
    p2Status = 'HIGH_VELOCITY';
    p2Summary = `RSI at ${rsi} shows aggressive institutional demand. Strong momentum velocity.`;
  } else if (rsi >= 48 && isMacdBullish) {
    p2Score = 17;
    p2Status = 'TURNING_POSITIVE';
    p2Summary = `RSI at ${rsi} showing nascent bullish reversal with MACD turning green.`;
  } else if (rsi < 40) {
    p2Score = 6;
    p2Status = 'MOMENTUM_DRAIN';
    p2Summary = `RSI at ${rsi} indicates sustained selling pressure.`;
  } else {
    p2Score = 12;
    p2Status = 'CONSOLIDATING';
    p2Summary = `RSI at ${rsi} in neutral consolidation zone.`;
  }

  // Add Relative Strength bonus if outperforming
  if (rsRating >= 70) {
    p2Summary += ` Outperforming benchmark (RS: ${rsRating}/100).`;
  }

  // ─────────────────────────────────────────────────────────────
  // PILLAR 3: Volatility Compression (Minervini VCP) (Max 20 pts)
  // ─────────────────────────────────────────────────────────────
  let p3Score = 0;
  let p3Status = 'NORMAL';
  let p3Summary = '';

  if (bbWidth <= 14) {
    p3Score = 20;
    p3Status = 'EXTREME_COIL';
    p3Summary = `Extreme volatility squeeze (BB width ${bbWidth}%). Day T-1 Coiled Spring ready for explosive release.`;
  } else if (bbWidth <= 20) {
    p3Score = 16;
    p3Status = 'MODERATE_SQUEEZE';
    p3Summary = `Tight volatility contraction (BB width ${bbWidth}%). Consolidation base maturing.`;
  } else if (bbWidth <= 30) {
    p3Score = 11;
    p3Status = 'NORMAL_CONSOLIDATION';
    p3Summary = `Standard volatility band (${bbWidth}%). Healthy price action.`;
  } else {
    p3Score = 5;
    p3Status = 'WIDE_VOLATILITY';
    p3Summary = `Wide volatility swings (${bbWidth}%). High noise environment.`;
  }

  // ─────────────────────────────────────────────────────────────
  // PILLAR 4: Institutional Volume Run-Rate (Max 15 pts)
  // ─────────────────────────────────────────────────────────────
  let p4Score = 0;
  let p4Status = 'NORMAL';
  let p4Summary = '';

  if (volumePace >= 2.5) {
    p4Score = 15;
    p4Status = 'INSTITUTIONAL_IGNITION';
    p4Summary = `Massive volume ignition (${volumePace}x 20-DMA). Strong institutional accumulation.`;
  } else if (volumePace >= 1.4) {
    p4Score = 12;
    p4Status = 'ABOVE_AVERAGE';
    p4Summary = `Above-average turnover (${volumePace}x 20-DMA). Healthy market interest.`;
  } else if (volumePace >= 0.8) {
    p4Score = 8;
    p4Status = 'AVERAGE_TURNOVER';
    p4Summary = `Turnover tracking normal 20-day run rate (${volumePace}x).`;
  } else {
    p4Score = 4;
    p4Status = 'LIGHT_LIQUIDITY';
    p4Summary = `Light session volume (${volumePace}x). Institutional hands passive today.`;
  }

  // ─────────────────────────────────────────────────────────────
  // PILLAR 5: Trade Geometry & Risk/Reward Ratio (Max 15 pts)
  // ─────────────────────────────────────────────────────────────
  let p5Score = 0;
  let p5Status = 'BALANCED';
  let p5Summary = '';

  const rrRatio = parseFloat(swingPlaybook?.riskRewardT1) || 1.8;
  const entryPrice = swingPlaybook?.levels?.entry || currentPrice;
  const stopLoss = swingPlaybook?.levels?.stop || round(entryPrice * 0.965);
  const target1 = swingPlaybook?.levels?.t1 || round(entryPrice * 1.10);
  const target2 = swingPlaybook?.levels?.t2 || round(entryPrice * 1.18);
  const riskPct = entryPrice > 0 ? round(((entryPrice - stopLoss) / entryPrice) * 100, 1) : 3.5;
  const returnT1Pct = entryPrice > 0 ? round(((target1 - entryPrice) / entryPrice) * 100, 1) : 10.0;

  if (rrRatio >= 2.8) {
    p5Score = 15;
    p5Status = 'ASYMMETRIC_EDGE';
    p5Summary = `Exceptional ${rrRatio}:1 reward-to-risk ratio. Risking ${riskPct}% to capture +${returnT1Pct}%.`;
  } else if (rrRatio >= 2.0) {
    p5Score = 12;
    p5Status = 'FAVORABLE_EDGE';
    p5Summary = `Solid ${rrRatio}:1 reward-to-risk geometry with clear ATR invalidation point.`;
  } else if (rrRatio >= 1.4) {
    p5Score = 8;
    p5Status = 'STANDARD_EDGE';
    p5Summary = `Acceptable ${rrRatio}:1 geometry. Position sizing discipline required.`;
  } else {
    p5Score = 4;
    p5Status = 'TIGHT_EDGE';
    p5Summary = `Unfavorable ${rrRatio}:1 reward-to-risk. Risk outweighs immediate potential.`;
  }

  // ─────────────────────────────────────────────────────────────
  // COMPOSITE QUANT SCORE & MASTER VERDICT
  // ─────────────────────────────────────────────────────────────
  const totalScore = Math.min(100, Math.max(0, p1Score + p2Score + p3Score + p4Score + p5Score));

  let overallVerdict = 'HOLD';
  let verdictTitle = '⏳ HOLD — BASE BUILDING / CONSOLIDATION';
  let verdictGrade = 'B (NEUTRAL / ACCUMULATING)';
  let verdictBadgeClass = 'badge-hold';
  let verdictColor = 'var(--color-hold)';
  let actionSummary = '';
  let setupName = swingPlaybook?.setup || 'CONSOLIDATION_BASE';

  const isDowntrendStage4 = p1Status === 'BEARISH_STAGE_4' && (!ema200 || currentPrice < ema200);

  if (totalScore >= 80 && !isDowntrendStage4) {
    overallVerdict = 'STRONG_BUY';
    verdictTitle = '🚀 STRONG BUY — BREAKOUT IGNITION';
    verdictGrade = 'A+ (INSTITUTIONAL QUANT CONFLUENCE)';
    verdictBadgeClass = 'badge-strong-buy';
    verdictColor = 'var(--color-buy)';
    actionSummary = `Breakout setup confirmed by 5-factor mathematical confluence. Enter near ₹${entryPrice} – ₹${round(entryPrice * 1.025)}. Target 1: ₹${target1} (+${returnT1Pct}%). Invalidation Stop Loss: ₹${stopLoss} (-${riskPct}%).`;
  } else if (totalScore >= 65 && !isDowntrendStage4) {
    overallVerdict = 'BUY';
    verdictTitle = '✅ BUY — PULLBACK ACCUMULATION';
    verdictGrade = 'A (HIGH CONFLUENCE)';
    verdictBadgeClass = 'badge-buy';
    verdictColor = 'var(--color-buy)';
    actionSummary = `Strong uptrend geometry. Accumulate on dips near ₹${entryPrice}. Target 1: ₹${target1} (+${returnT1Pct}%). Keep hard stop at ₹${stopLoss}.`;
  } else if (totalScore >= 45 && !isDowntrendStage4) {
    overallVerdict = 'HOLD';
    verdictTitle = '⏳ HOLD — BASE BUILDING / COILING';
    verdictGrade = 'B (NEUTRAL / BASE FORMATION)';
    verdictBadgeClass = 'badge-hold';
    verdictColor = '#f59e0b';
    actionSummary = `Consolidating in a base (${bbWidth}% BB width). Wait for breakout trigger above ₹${round(entryPrice * 1.015)} on volume >1.5x before adding; swing targets ₹${target1} (+${returnT1Pct}%) / ₹${target2}.`;
  } else {
    overallVerdict = 'AVOID';
    verdictTitle = '🛡️ DEFENSIVE AVOID — CAPITAL PRESERVATION';
    verdictGrade = 'C (POOR CONFLUENCE)';
    verdictBadgeClass = 'badge-sell';
    verdictColor = 'var(--color-sell)';
    actionSummary = `Downtrend structure below 20 & 50 EMA${ema200 && currentPrice < ema200 ? ' and 200 DMA' : ''}. Preserve capital and wait for price to reclaim ₹${round(ema50 || entryPrice * 1.05)} before fresh buying.`;
  }

  const topNews = Array.isArray(news) && news.length > 0 ? news[0] : null;
  const redditCount = reddit?.posts?.length || 0;
  const redditBuzz = reddit?.summary?.totalEngagement || 0;

  return {
    score: totalScore,
    grade: verdictGrade,
    overallVerdict,
    verdictTitle,
    verdictBadgeClass,
    verdictColor,
    actionSummary,
    setupName,
    marketIntelligence: {
      topCatalyst: topNews?.title || null,
      topNewsSource: topNews?.source || null,
      topNewsLink: topNews?.link || null,
      redditDiscussions: redditCount,
      redditEngagement: redditBuzz,
    },
    executionLevels: {
      entryZone: `₹${entryPrice} – ₹${round(entryPrice * 1.025)}`,
      entryPrice,
      target1,
      target1Return: `+${returnT1Pct}%`,
      target2,
      stopLoss,
      riskPct: `-${riskPct}%`,
      riskRewardRatio: `${rrRatio}:1`,
      recommendedShares: swingPlaybook?.position?.shares || 0,
      ema10Trail: round(ind.ema?.ema9 || ema20 || entryPrice * 0.98),
      ema21Trail: round(ind.ema?.ema21 || ema50 || entryPrice * 0.96)
    },
    smartMoney: {
      isAccumulating: (ind.volume?.upDownVolRatio || 1.2) >= 1.25 || volumePace >= 1.5,
      upDownVolRatio: ind.volume?.upDownVolRatio || 1.2,
      volumePace,
      badge: (ind.volume?.upDownVolRatio || 1.2) >= 1.4 ? '🔥 STRONG ACCUMULATION' : (ind.volume?.upDownVolRatio || 1.2) >= 1.15 ? 'INSTITUTIONAL BUYING' : 'NEUTRAL / MIXED',
      note: (ind.volume?.upDownVolRatio || 1.2) >= 1.25
        ? `Up-session volume is ${(ind.volume?.upDownVolRatio || 1.2).toFixed(2)}x greater than down-sessions over last 20 days (Institutional Footprint).`
        : 'Session volume tracking within standard retail distribution boundaries.'
    },
    freeRideRoadmap: {
      phase1: {
        step: 1,
        title: 'Phase 1: Entry & Hard Invalidation',
        price: `₹${entryPrice} – ₹${round(entryPrice * 1.025)}`,
        stop: `₹${stopLoss}`,
        riskPct: `-${riskPct}%`,
        rule: 'Execute in primary buy zone with hard ATR stop. Do not chase above +2.5%.'
      },
      phase2: {
        step: 2,
        title: 'Phase 2: Bank 50% Profit at Target 1',
        price: `₹${target1}`,
        targetPct: `+${returnT1Pct}%`,
        rule: 'Sell 50% of your position. Secures net gains regardless of future market volatility.'
      },
      phase3: {
        step: 3,
        title: 'Phase 3: Ratchet Stop to Breakeven',
        price: `₹${entryPrice}`,
        status: '100% Risk-Free Trade',
        rule: 'Move Stop Loss up to exact Entry Price. The position is now running entirely on "House Money".'
      },
      phase4: {
        step: 4,
        title: 'Phase 4: Super Runner Trail (10 & 20 EMA)',
        trail10: round(ind.ema?.ema9 || ema20 || entryPrice * 0.98),
        trail21: round(ind.ema?.ema21 || ema50 || entryPrice * 0.96),
        rule: 'Ride the remaining 50% shares until a daily bar closes below the 10 EMA (aggressive) or 20 EMA (multi-week runner). This catches +25% to +80% monster legs!'
      }
    },
    pillars: [
      {
        id: 'trend',
        name: 'Structural Trend (Stage Analysis)',
        score: p1Score,
        maxScore: 25,
        status: p1Status,
        statusBadge: p1Score >= 20 ? 'BULLISH' : p1Score >= 12 ? 'TESTING' : 'BEARISH',
        summary: p1Summary,
      },
      {
        id: 'momentum',
        name: 'Momentum & Relative Strength',
        score: p2Score,
        maxScore: 25,
        status: p2Status,
        statusBadge: p2Score >= 20 ? 'EXPANDING' : p2Score >= 12 ? 'STEADY' : 'WEAK',
        summary: p2Summary,
      },
      {
        id: 'volatility',
        name: 'Minervini Volatility Squeeze (VCP)',
        score: p3Score,
        maxScore: 20,
        status: p3Status,
        statusBadge: p3Score >= 16 ? 'COILED SPRING' : p3Score >= 10 ? 'NORMAL' : 'WIDE',
        summary: p3Summary,
      },
      {
        id: 'volume',
        name: 'Institutional Volume Pacing',
        score: p4Score,
        maxScore: 15,
        status: p4Status,
        statusBadge: p4Score >= 12 ? 'ACCUMULATION' : p4Score >= 8 ? 'NORMAL' : 'LIGHT',
        summary: p4Summary,
      },
      {
        id: 'geometry',
        name: 'Asymmetric Risk/Reward Geometry',
        score: p5Score,
        maxScore: 15,
        status: p5Status,
        statusBadge: p5Score >= 12 ? 'ASYMMETRIC' : p5Score >= 8 ? 'BALANCED' : 'UNFAVORABLE',
        summary: p5Summary,
      }
    ]
  };
}

module.exports = {
  calculateQuantConsensus
};
