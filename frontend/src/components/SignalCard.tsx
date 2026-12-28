import { VisibleStockQuote } from './VisibleStockQuote';
import React, { useState } from 'react';
import { ChevronDown, ChevronUp, Copy, Check, ExternalLink, GitCommit, LockKeyhole, ShieldAlert, Sparkles, TrendingUp, BookOpen, X, AlertTriangle, Info } from 'lucide-react';
import { apiClient } from '../api/client';
import { AiResearchCard } from './AiResearchCard';
import { ResearchDesk } from './ResearchDesk';
import { tradingViewChartUrl } from '../utils/tradingView';
import { DecisionAudit, Signal, OpportunityDossier } from '../types';

interface SignalCardProps {
  signal: Signal;
  onOpenChart?: (symbol: string) => void;
  onTakeTrade?: (signal: Signal) => void;
}

export const SignalCard: React.FC<SignalCardProps> = ({
  signal,
  onOpenChart,
  onTakeTrade,
}) => {
  const [expandedWhy, setExpandedWhy] = useState(false);
  const [expandedChecklist, setExpandedChecklist] = useState(false);
  const [expandedTrail, setExpandedTrail] = useState(false);
  const [auditData, setAuditData] = useState<DecisionAudit | null>(null);
  const [loadingAudit, setLoadingAudit] = useState(false);
  const [copied, setCopied] = useState(false);
  const [showDossier, setShowDossier] = useState(false);
  const [dossier, setDossier] = useState<OpportunityDossier | null>(null);
  const [loadingDossier, setLoadingDossier] = useState(false);
  const [dossierError, setDossierError] = useState<string | null>(null);

  const openDossier = async () => {
    setShowDossier(true);
    if (!dossier) {
      try {
        setLoadingDossier(true);
        setDossierError(null);
        const data = await apiClient.getOpportunityDossier(signal.symbol, signal.market);
        setDossier(data);
      } catch (err: any) {
        setDossierError(err.message || 'Failed to fetch opportunity dossier');
      } finally {
        setLoadingDossier(false);
      }
    }
  };

  const toggleDecisionTrail = async () => {
    if (!expandedTrail && !auditData) {
      try {
        setLoadingAudit(true);
        const audits = await apiClient.getDecisionAudits(signal.symbol, signal.market);
        if (audits && audits.length > 0) {
          setAuditData(audits[0]);
        }
      } catch (e) {
        console.error('Failed to load decision trail:', e);
      } finally {
        setLoadingAudit(false);
      }
    }
    setExpandedTrail(!expandedTrail);
  };

  const copyOrderSummary = () => {
    const text = `BUY ${signal.symbol} | Trigger: ${signal.trigger.toFixed(2)} | SL: ${signal.stop.toFixed(2)} | Target: ${signal.target1.toFixed(2)} | Qty: ${signal.qty}`;
    navigator.clipboard.writeText(text);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  const getStateBadge = (state: string) => {
    switch (state) {
      case 'TRIGGERED_PROVISIONAL':
      case 'TRIGGERED_CONFIRMED':
        return 'bg-emerald-500/20 text-emerald-400 border-emerald-500/30';
      case 'APPROACHING':
        return 'bg-amber-500/20 text-amber-300 border-amber-500/30 animate-pulse';
      case 'EXTENDED':
      case 'BROKE_OUT_TODAY':
        return 'bg-purple-500/20 text-purple-300 border-purple-500/30';
      case 'PRE_BREAKOUT_WATCHLIST':
        return 'bg-amber-950 text-amber-300 border-amber-800';
      case 'INVALIDATED':
        return 'bg-rose-500/20 text-rose-400 border-rose-500/30';
      default:
        return 'bg-blue-500/20 text-blue-300 border-blue-500/30';
    }
  };

  const getNewsBadge = (status?: string) => {
    switch (status) {
      case 'CLEAR':
        return 'bg-emerald-950 text-emerald-400 border-emerald-800';
      case 'REVIEW':
        return 'bg-amber-950 text-amber-400 border-amber-800';
      case 'BLOCKED':
        return 'bg-rose-950 text-rose-400 border-rose-800';
      default:
        return 'bg-slate-800 text-slate-300 border-slate-700';
    }
  };

  const getSetupLabel = (setup?: string, state?: string) => {
    if (state === 'NO_SETUP') return 'No Setup Detected';
    if (!setup) return 'Setup Pending';
    if (setup === 'VCP') return 'Tight-Base (VCP)';
    if (setup === 'PULLBACK') return 'Pullback 20 EMA';
    if (setup === 'BREAKOUT') return 'Pivot Breakout';
    if (setup === 'MONITORING') return 'Monitoring Base';
    if (setup === 'NO_SETUP') return 'No Setup Detected';
    return setup;
  };

  const currencySymbol = signal.market === 'IN' ? '₹' : '$';
  const isActionable = signal.state !== 'NO_SETUP' && signal.state !== 'BLOCKED' && signal.state !== 'INVALIDATED' && (signal.trigger || 0) > 0;
  const cleanReasons = (signal.reasons || []).filter(
    (r) => typeof r === 'string' && r.trim().length > 0 && !r.includes('price 0.00')
  );
  const blockedReason = signal.blocked_reason || (() => {
    const stage = signal.decision_stages?.find((candidate) => candidate.status === 'BLOCK');
    const check = stage?.checks.find((candidate) => !candidate.passed);
    if (!stage || !check) return null;
    return {
      stage: stage.stage_name,
      check: check.name,
      value: String(check.value),
      threshold: String(check.threshold),
      note: check.note || 'This check must pass before the setup can proceed.',
    };
  })();

  return (
    <div className={`bg-slate-900/90 border rounded-xl p-5 flex flex-col gap-4 shadow-lg transition-all ${
      isActionable ? 'border-slate-800 hover:border-slate-700' : 'border-slate-800/60 opacity-80'
    }`}>
      {/* Top Header */}
      <div className="flex items-center justify-between flex-wrap gap-2">
        <div className="flex items-center gap-3">
          <div><h3 className="text-xl font-bold tracking-tight text-slate-100">{signal.symbol}</h3><VisibleStockQuote symbol={signal.symbol} market={signal.market} /></div>
          <span className="text-xs px-2.5 py-0.5 rounded-full font-semibold border bg-slate-800/80 text-indigo-300 border-indigo-500/20">
            {getSetupLabel(signal.setup, signal.state)}
          </span>
          <span className={`text-xs px-2.5 py-0.5 rounded-full font-medium border ${getStateBadge(signal.state)}`}>
            {signal.state === 'BROKE_OUT_TODAY' ? 'BROKE OUT TODAY · DO NOT CHASE' : signal.state.replace(/_/g, ' ')}
          </span>
        </div>
        <div className="flex items-center gap-2 text-xs">
          {/* Gap Risk */}
          <span className="px-2 py-0.5 rounded bg-slate-800 text-slate-300 border border-slate-700/60" title="95th percentile historical adverse overnight gap">
            Gap: {(signal.gap95 * 100).toFixed(1)}%
          </span>
          {/* Cost in R */}
          <span className={`px-2 py-0.5 rounded border ${signal.cost_in_r > 0.20 ? 'bg-amber-950/60 text-amber-300 border-amber-800' : 'bg-slate-800 text-slate-300 border-slate-700/60'}`} title="Round-trip cost in units of planned risk R">
            Cost: {signal.cost_in_r.toFixed(2)}R
          </span>
          {/* News Coverage */}
          <span className={`px-2 py-0.5 rounded border font-semibold ${getNewsBadge(signal.news_coverage?.status)}`} title="News & Corporate Announcement Verification">
            News: {signal.news_coverage?.status || 'UNKNOWN'}
          </span>
          {/* Sector Group Momentum (Phase 3.3) */}
          {signal.evidence?.sector_trend && (
            <span
              className={`px-2 py-0.5 rounded border font-semibold ${
                signal.evidence.sector_trend === 'LEADING'
                  ? 'bg-emerald-950 text-emerald-300 border-emerald-800'
                  : signal.evidence.sector_trend === 'LAGGING'
                  ? 'bg-rose-950 text-rose-300 border-rose-800'
                  : 'bg-slate-800 text-slate-300 border-slate-700/60'
              }`}
              title={`Sector: ${signal.evidence.sector_name || 'General'}${signal.evidence.sector_peer_rank ? ` · ${signal.evidence.sector_peer_rank}` : ''}`}
            >
              {signal.evidence.sector_trend === 'LEADING'
                ? '▲ Leading Group'
                : signal.evidence.sector_trend === 'LAGGING'
                ? '▼ Lagging Group'
                : 'Group Neutral'}
            </span>
          )}
        </div>
      </div>

      {signal.state === 'BLOCKED' && blockedReason && (
        <div
          className="flex items-start gap-2 rounded-lg border border-rose-900/70 bg-rose-950/30 px-3 py-2 text-xs text-rose-200"
          title={blockedReason.note}
        >
          <LockKeyhole className="mt-0.5 h-3.5 w-3.5 shrink-0 text-rose-400" />
          <span><strong>BLOCKED: {blockedReason.stage}</strong> / {blockedReason.check}: <span className="font-mono">{blockedReason.value}</span> vs <span className="font-mono">{blockedReason.threshold}</span></span>
        </div>
      )}

      <ResearchDesk signal={signal} />

      {/* Primary Key Metrics Grid */}
      <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 bg-slate-950/70 p-3 rounded-lg border border-slate-800/80">
        <div>
          <span className="text-xs text-slate-400 block">Buy Above Trigger</span>
          <span className={`text-base font-bold font-mono ${signal.trigger > 0 ? 'text-emerald-400' : 'text-slate-500'}`}>
            {signal.trigger > 0 ? `${currencySymbol}${signal.trigger.toFixed(2)}` : '—'}
          </span>
        </div>
        <div>
          <span className="text-xs text-slate-400 block">Stop Loss</span>
          <span className={`text-base font-bold font-mono ${signal.stop > 0 ? 'text-rose-400' : 'text-slate-500'}`}>
            {signal.stop > 0 ? `${currencySymbol}${signal.stop.toFixed(2)}` : '—'}
          </span>
        </div>
        <div>
          <span className="text-xs text-slate-400 block">Target 1 (2R)</span>
          <span className={`text-base font-bold font-mono ${signal.target1 > 0 ? 'text-cyan-400' : 'text-slate-500'}`}>
            {signal.target1 > 0 ? `${currencySymbol}${signal.target1.toFixed(2)}` : '—'}
          </span>
        </div>
        <div>
          <span className="text-xs text-slate-400 block">Planned Sizing</span>
          <span className="text-base font-bold text-indigo-300 font-mono">
            {signal.qty > 0 ? (
              <>
                {signal.qty} sh <span className="text-xs text-slate-400">({currencySymbol}{signal.risk_amount.toFixed(0)} risk)</span>
              </>
            ) : (
              <span className="text-slate-500 text-xs">No Active Risk</span>
            )}
          </span>
        </div>
      </div>

      {/* 4-Factor Explainable Scoring Breakdown (Phase 3.1 & 3.2) */}
      {signal.factors && (
        <div className="bg-slate-950/60 p-2.5 rounded-lg border border-slate-800/80 space-y-1.5">
          <div className="flex items-center justify-between text-xs">
            <span className="font-semibold text-slate-300 flex items-center gap-1">
              <Sparkles className="w-3.5 h-3.5 text-indigo-400" />
              Factor Breakdown
            </span>
            <span className="text-[11px] font-mono font-bold text-indigo-300">
              Score: {signal.factors.composite_score.toFixed(1)}/100
            </span>
          </div>
          <div className="grid grid-cols-4 gap-1 text-[10px] text-center font-mono">
            <div className="bg-slate-900 p-1 rounded border border-slate-800" title="Technical base contraction & pivot tightness">
              <span className="text-slate-400 block text-[9px]">Tech (40%)</span>
              <span className="font-bold text-emerald-400">{signal.factors.technical_score.toFixed(0)}</span>
            </div>
            <div className="bg-slate-900 p-1 rounded border border-slate-800" title="Sector relative strength percentile">
              <span className="text-slate-400 block text-[9px]">Sector (25%)</span>
              <span className="font-bold text-cyan-400">{signal.factors.sector_score.toFixed(0)}</span>
            </div>
            <div className="bg-slate-900 p-1 rounded border border-slate-800" title="Fundamental health checklist green/red ratio">
              <span className="text-slate-400 block text-[9px]">Fund (20%)</span>
              <span className="font-bold text-amber-400">{signal.factors.fundamental_score.toFixed(0)}</span>
            </div>
            <div className="bg-slate-900 p-1 rounded border border-slate-800" title="Catalyst recency & earnings clearance">
              <span className="text-slate-400 block text-[9px]">Catalyst (15%)</span>
              <span className="font-bold text-purple-400">{signal.factors.catalyst_score.toFixed(0)}</span>
            </div>
          </div>
          {signal.factors.summary_rationale && (
            <p className="text-[11px] text-slate-400 italic pt-0.5 leading-snug">
              "{signal.factors.summary_rationale}"
            </p>
          )}
        </div>
      )}

      {/* Linked Primary Evidence & News Catalysts (Provenance) */}
      {signal.evidence && signal.evidence.catalysts && signal.evidence.catalysts.length > 0 && (
        <div className="bg-slate-950/40 p-2 rounded border border-slate-800/60 text-xs">
          <span className="text-[10px] uppercase font-bold tracking-wider text-slate-400 block mb-1">
            Linked Catalysts & Primary Sources ({signal.evidence.catalysts.length})
          </span>
          <div className="space-y-1">
            {signal.evidence.catalysts.slice(0, 2).map((cat) => (
              <div key={cat.id} className="flex items-start justify-between gap-1 text-[11px]">
                <a
                  href={cat.source_url || '#'}
                  target="_blank"
                  rel="noreferrer"
                  className="text-indigo-300 hover:underline truncate max-w-[240px] flex items-center gap-1"
                >
                  <ExternalLink className="w-2.5 h-2.5 flex-shrink-0" />
                  {cat.title}
                </a>
                <span className="text-[10px] text-slate-500 flex-shrink-0">
                  {cat.source}
                </span>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Expandable Why section */}
      <div>
        <button
          onClick={() => setExpandedWhy(!expandedWhy)}
          className="flex items-center justify-between w-full text-xs text-slate-300 font-medium py-1 hover:text-indigo-400"
        >
          <span className="flex items-center gap-1.5">
            <Sparkles className="w-3.5 h-3.5 text-indigo-400" />
            Signal Reasoning ({cleanReasons.length} factors)
          </span>
          {expandedWhy ? <ChevronUp className="w-4 h-4" /> : <ChevronDown className="w-4 h-4" />}
        </button>
        {expandedWhy && (
          <ul className="mt-2 text-xs text-slate-300 space-y-1 pl-4 list-disc bg-slate-950/40 p-2.5 rounded border border-slate-800/60">
            {cleanReasons.map((r, i) => (
              <li key={i}>{r}</li>
            ))}
          </ul>
        )}
      </div>

      {/* Expandable Checklist */}
      {signal.checklist && signal.checklist.length > 0 && (
        <div>
          <button
            onClick={() => setExpandedChecklist(!expandedChecklist)}
            className="flex items-center justify-between w-full text-xs text-slate-300 font-medium py-1 hover:text-indigo-400"
          >
            <span className="flex items-center gap-1.5">
              <TrendingUp className="w-3.5 h-3.5 text-blue-400" />
              Minervini Trend Template Checklist ({signal.checklist.filter(c => c.passed).length}/{signal.checklist.length} Passed)
            </span>
            {expandedChecklist ? <ChevronUp className="w-4 h-4" /> : <ChevronDown className="w-4 h-4" />}
          </button>
          {expandedChecklist && (
            <div className="mt-2 grid grid-cols-1 sm:grid-cols-2 gap-1.5 bg-slate-950/40 p-2.5 rounded border border-slate-800/60 text-xs">
              {signal.checklist.map((c, i) => (
                <div key={i} className="flex items-center gap-2">
                  <span className={`w-3.5 h-3.5 rounded-full flex items-center justify-center text-[10px] font-bold ${c.passed ? 'bg-emerald-950 text-emerald-400' : 'bg-rose-950 text-rose-400'}`}>
                    {c.passed ? '✓' : '✗'}
                  </span>
                  <span className="text-slate-300 truncate">{c.rule}</span>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {/* Decision Trail (Spec 3.11, 4.5) */}
      <div>
        <button
          onClick={toggleDecisionTrail}
          className="flex items-center justify-between w-full text-xs text-slate-300 font-medium py-1 hover:text-cyan-400"
        >
          <span className="flex items-center gap-1.5">
            <GitCommit className="w-3.5 h-3.5 text-cyan-400" />
            Decision Trail: 7-Stage Quantitative Audit (Spec 3.11)
          </span>
          {expandedTrail ? <ChevronUp className="w-4 h-4" /> : <ChevronDown className="w-4 h-4" />}
        </button>
        {expandedTrail && (
          <div className="mt-2 bg-slate-950/60 p-3 rounded-lg border border-slate-800/80 text-xs flex flex-col gap-2.5">
            {loadingAudit ? (
              <span className="text-slate-400 italic">Loading stage audit trail...</span>
            ) : auditData ? (
              <div className="flex flex-col gap-3">
                <div className="flex items-center justify-between text-[11px] text-slate-400 border-b border-slate-800 pb-1.5">
                  <span>Audit Mode: <strong className="text-slate-200">{auditData.mode}</strong></span>
                  <span>Decision: <strong className={`font-bold ${auditData.final_decision === 'PASS' ? 'text-emerald-400' : 'text-rose-400'}`}>{auditData.final_decision}</strong></span>
                  <span>Hash: <code className="text-[10px] text-slate-400">{auditData.config_hash?.slice(0, 8)}</code></span>
                </div>
                <div className="flex flex-col gap-2">
                  {auditData.stages.map((stage, idx) => (
                    <div key={idx} className="p-2 rounded bg-slate-900 border border-slate-800">
                      <div className="flex items-center justify-between mb-1">
                        <span className="font-semibold text-slate-200">{stage.stage_name}</span>
                        <span className={`text-[10px] px-1.5 py-0.5 rounded font-bold ${stage.status === 'PASS' ? 'bg-emerald-950 text-emerald-400' : stage.status === 'WAIT' ? 'bg-amber-950 text-amber-400' : 'bg-rose-950 text-rose-400'}`}>
                          {stage.status}
                        </span>
                      </div>
                      <div className="flex flex-col gap-1 text-[11px] pl-1">
                        {stage.checks.map((chk, cIdx) => (
                          <div key={cIdx} className="flex items-center justify-between text-slate-400">
                            <span>• {chk.name}</span>
                            <span className={chk.passed ? 'text-slate-300 font-mono' : 'text-rose-400 font-mono'}>
                              {String(chk.value)} {chk.threshold ? `(Target: ${chk.threshold})` : ''}
                            </span>
                          </div>
                        ))}
                      </div>
                      {stage.rejection_reasons && stage.rejection_reasons.length > 0 && (
                        <div className="mt-1 text-[11px] text-rose-400 pl-1 border-t border-rose-900/30 pt-1">
                          Rejections: {stage.rejection_reasons.join('; ')}
                        </div>
                      )}
                    </div>
                  ))}
                </div>
              </div>
            ) : (
              <div className="flex flex-col gap-1.5 text-slate-400">
                <span className="text-[11px] text-emerald-400 font-semibold">Stage Checklist Verification:</span>
                <span>1. Scanner: Regime Bullish, Universe liquid &gt; ADV ₹10Cr</span>
                <span>2. Setup Validator: VCP Base depth &le; 20%, 2+ contractions, tight volume</span>
                <span>3. News Analyst: Results &gt; 7 days out, zero critical RED disclosures</span>
                <span>4. Entry Planner: Buy-stop at trigger, max entry zone 1.5%</span>
                <span>5. Exit Planner: Stop at base low (&le;8%), 2R Target defined</span>
                <span>6. Position Sizer: Whole shares scaled by 95th gap risk</span>
                <span>7. Risk Validator: Cost &le; 0.25R, Heat &le; 6%, Circuit breakers open</span>
              </div>
            )}
          </div>
        )}
      </div>

      {/* Action Buttons */}
      <div className="flex items-center justify-between pt-2 border-t border-slate-800 flex-wrap gap-2 text-xs">
        <div className="flex items-center gap-2">
          <button
            onClick={copyOrderSummary}
            className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 transition-colors"
          >
            {copied ? <Check className="w-3.5 h-3.5 text-emerald-400" /> : <Copy className="w-3.5 h-3.5" />}
            {copied ? 'Copied Order' : 'Copy Order Summary'}
          </button>
          <button
            onClick={openDossier}
            className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-indigo-950/70 border border-indigo-800/60 hover:bg-indigo-900/80 text-indigo-200 transition-colors"
            title="Open AI Research Dossier"
          >
            <BookOpen className="w-3.5 h-3.5 text-indigo-400" />
            Research Dossier
          </button>
        </div>
        <div className="flex items-center gap-2">
          <a href={tradingViewChartUrl(signal.symbol, signal.market)} target="_blank" rel="noreferrer" className="flex items-center gap-1 rounded-lg bg-slate-800 px-3 py-1.5 text-slate-300 hover:bg-slate-700" title="Open this symbol on TradingView">
            <ExternalLink className="h-3.5 w-3.5" /> TradingView
          </a>
          {onOpenChart && (
            <button
              onClick={() => onOpenChart(signal.symbol)}
              className="flex items-center gap-1 px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-300 transition-colors"
            >
              <ExternalLink className="w-3.5 h-3.5" /> Chart
            </button>
          )}
          {onTakeTrade && isActionable ? (
            <button
              onClick={() => onTakeTrade(signal)}
              className="px-3.5 py-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-500 font-semibold text-white shadow-md transition-colors"
            >
              I Took This Trade
            </button>
          ) : (
            <span className="px-3 py-1.5 rounded-lg bg-slate-800/80 text-slate-500 border border-slate-700/40 text-[11px] font-medium">
              Not Actionable
            </span>
          )}
        </div>
      </div>

      {/* Research Dossier Modal */}
      {showDossier && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/80 backdrop-blur-sm overflow-y-auto">
          <div className="relative w-full max-w-3xl max-h-[90vh] overflow-y-auto bg-slate-900 border border-slate-700 rounded-xl p-6 shadow-2xl text-slate-200">
            {/* Close Button */}
            <button
              onClick={() => setShowDossier(false)}
              className="absolute top-4 right-4 p-1.5 rounded-lg text-slate-400 hover:text-white hover:bg-slate-800 transition-colors"
            >
              <X className="w-5 h-5" />
            </button>

            {/* Disclaimer Banner */}
            <div className="mb-4 p-3 bg-amber-950/40 border border-amber-800/60 rounded-lg flex items-start gap-2.5 text-xs text-amber-200">
              <ShieldAlert className="w-4 h-4 text-amber-400 flex-shrink-0 mt-0.5" />
              <div>
                <span className="font-semibold block mb-0.5">Informational Research Dossier Only — Not a Trading Directive</span>
                <span>Deterministic rules govern all orders. AI explanations are retrospective and synthetic; they do not alter risk limits, sizing, or deterministic invalidation.</span>
              </div>
            </div>

            {loadingDossier ? (
              <div className="py-12 flex flex-col items-center justify-center gap-3 text-slate-400">
                <div className="w-6 h-6 border-2 border-indigo-500 border-t-transparent rounded-full animate-spin" />
                <span className="text-sm">Synthesizing research evidence for {signal.symbol}...</span>
              </div>
            ) : dossierError ? (
              <div className="py-8 text-center text-rose-400">
                <AlertTriangle className="w-8 h-8 mx-auto mb-2 opacity-80" />
                <p className="font-semibold">{dossierError}</p>
              </div>
            ) : dossier ? (
              <div className="space-y-5">
                {/* Header */}
                <div className="flex items-center justify-between border-b border-slate-800 pb-3">
                  <div>
                    <div className="flex items-center gap-2">
                      <h3 className="text-xl font-bold text-white tracking-wide">{dossier.symbol}</h3>
                      <span className="text-xs px-2 py-0.5 rounded bg-slate-800 text-slate-300 font-mono">{dossier.market}</span>
                      <span className="text-xs px-2 py-0.5 rounded bg-indigo-950 text-indigo-300 border border-indigo-800/50">{dossier.sector}</span>
                    </div>
                    <span className="text-xs text-slate-400">
                      Tier: {dossier.tier} · State: <span className="font-mono text-slate-200">{dossier.state}</span>
                      {dossier.last_price != null ? ` · Recorded price: ${currencySymbol}${dossier.last_price.toFixed(2)}` : ''}
                    </span>
                  </div>
                  {dossier.factors && (
                    <div className="text-right">
                      <span className="text-xs text-slate-400 block">Opportunity Score</span>
                      <span className="text-2xl font-bold text-indigo-400 font-mono">{dossier.factors.composite_score.toFixed(0)}</span>
                      <span className="text-xs text-slate-500"> / 100</span>
                    </div>
                  )}
                </div>

                {/* Technical Setup & Explicit Invalidation */}
                <div className="bg-slate-950/60 p-4 rounded-lg border border-slate-800 space-y-2.5">
                  <span className="text-xs font-semibold uppercase tracking-wider text-slate-400 block">
                    Technical Setup & Invalidation Framework
                  </span>
                  <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 text-xs">
                    <div className="bg-slate-900 p-2 rounded border border-slate-800/80">
                      <span className="text-slate-400 block text-[10px]">Pattern</span>
                      <span className="font-bold text-slate-200">{dossier.setup.pattern}</span>
                    </div>
                    <div className="bg-slate-900 p-2 rounded border border-slate-800/80">
                      <span className="text-slate-400 block text-[10px]">Trigger Level</span>
                      <span className="font-bold text-slate-200">
                        {dossier.setup.trigger != null ? `${currencySymbol}${dossier.setup.trigger.toFixed(2)}` : 'None (No setup)'}
                      </span>
                    </div>
                    <div className="bg-slate-900 p-2 rounded border border-slate-800/80">
                      <span className="text-slate-400 block text-[10px]">Hard Stop</span>
                      <span className="font-bold text-rose-400">
                        {dossier.setup.stop != null ? `${currencySymbol}${dossier.setup.stop.toFixed(2)}` : 'None'}
                      </span>
                    </div>
                    <div className="bg-slate-900 p-2 rounded border border-slate-800/80">
                      <span className="text-slate-400 block text-[10px]">Target 1 / R:R</span>
                      <span className="font-bold text-emerald-400">
                        {dossier.setup.target1 != null ? `${currencySymbol}${dossier.setup.target1.toFixed(2)} (${dossier.setup.risk_reward_ratio != null ? dossier.setup.risk_reward_ratio + 'R' : 'N/A'})` : 'None'}
                      </span>
                    </div>
                  </div>

                  {dossier.setup.invalidation_rules && dossier.setup.invalidation_rules.length > 0 && (
                    <div className="mt-2 text-xs space-y-1">
                      <span className="text-slate-400 font-medium block text-[11px]">Strict Invalidation Rules:</span>
                      <ul className="list-disc pl-4 space-y-0.5 text-slate-300">
                        {dossier.setup.invalidation_rules.map((rule, idx) => (
                          <li key={idx}>{rule}</li>
                        ))}
                      </ul>
                    </div>
                  )}
                </div>

                {/* AI Research Thesis: Bull vs Bear Case */}
                {dossier.ai_thesis && (
                  <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                    {/* Bull Case */}
                    <div className="bg-emerald-950/20 border border-emerald-800/40 rounded-lg p-4 space-y-2">
                      <div className="flex items-center justify-between">
                        <span className="text-xs font-bold text-emerald-400 flex items-center gap-1.5">
                          <TrendingUp className="w-4 h-4" /> Recorded Supportive Evidence
                        </span>
                        <span className="text-[10px] px-1.5 py-0.5 rounded bg-emerald-900/40 text-emerald-300 border border-emerald-700/50">
                          {dossier.ai_thesis.bull_case.confidence_level}
                        </span>
                      </div>
                      <ul className="text-xs text-slate-300 space-y-1.5 pl-4 list-disc">
                        {dossier.ai_thesis.bull_case.evidence.map((point, idx) => (
                          <li key={idx} className="leading-relaxed">{point}</li>
                        ))}
                      </ul>
                    </div>

                    {/* Bear Case */}
                    <div className="bg-rose-950/20 border border-rose-800/40 rounded-lg p-4 space-y-2">
                      <div className="flex items-center justify-between">
                        <span className="text-xs font-bold text-rose-400 flex items-center gap-1.5">
                          <AlertTriangle className="w-4 h-4" /> Headwinds & Risks
                        </span>
                        <span className="text-[10px] px-1.5 py-0.5 rounded bg-rose-900/40 text-rose-300 border border-rose-700/50">
                          {dossier.ai_thesis.bear_case.confidence_level}
                        </span>
                      </div>
                      <ul className="text-xs text-slate-300 space-y-1.5 pl-4 list-disc">
                        {dossier.ai_thesis.bear_case.evidence.map((point, idx) => (
                          <li key={idx} className="leading-relaxed">{point}</li>
                        ))}
                      </ul>
                    </div>
                  </div>
                )}

                {/* Sector Momentum & Cohort Information */}
                {dossier.evidence && (
                  <div className="bg-slate-950/60 p-3 rounded-lg border border-slate-800 text-xs space-y-1">
                    <span className="text-[11px] font-semibold text-slate-400 uppercase tracking-wider block">
                      Sector Momentum & Cohort Sample
                    </span>
                    <div className="flex items-center justify-between flex-wrap gap-2 text-slate-300 pt-1">
                      <span>Group: <strong className="text-white">{dossier.evidence.sector_name || 'General'}</strong></span>
                      <span>
                        Trend: <strong className={dossier.evidence.sector_trend === 'LEADING' ? 'text-emerald-400' : dossier.evidence.sector_trend === 'LAGGING' ? 'text-rose-400' : 'text-slate-300'}>
                          {dossier.evidence.sector_trend || 'UNKNOWN'}
                        </strong>
                      </span>
                      {dossier.evidence.sector_rs_rank != null && (
                        <span>Cohort RS: <strong className="text-indigo-400 font-mono">{(dossier.evidence.sector_rs_rank * 100).toFixed(0)}th pctl</strong></span>
                      )}
                      {dossier.evidence.cohort_sample_size != null && (
                        <span className="text-slate-500">Sample size: n={dossier.evidence.cohort_sample_size}</span>
                      )}
                    </div>
                  </div>
                )}

                {/* Verified Catalysts and Citations */}
                {dossier.evidence && dossier.evidence.catalysts && dossier.evidence.catalysts.length > 0 && (
                  <div className="bg-slate-950/60 p-3 rounded-lg border border-slate-800 text-xs space-y-2">
                    <span className="text-[11px] font-semibold text-slate-400 uppercase tracking-wider block">
                      Verified Primary Sources & Disclosures ({dossier.evidence.catalysts.length})
                    </span>
                    <div className="space-y-1.5">
                      {dossier.evidence.catalysts.map((cat) => (
                        <div key={cat.id} className="flex items-start justify-between gap-2 text-xs bg-slate-900/80 p-2 rounded border border-slate-800">
                          <div>
                            <a
                              href={cat.source_url || '#'}
                              target="_blank"
                              rel="noreferrer"
                              className="text-indigo-300 hover:underline font-medium flex items-center gap-1"
                            >
                              <ExternalLink className="w-3 h-3 flex-shrink-0" />
                              {cat.title}
                            </a>
                            <span className="text-[10px] text-slate-400 block mt-0.5">
                              Source: {cat.source} {cat.published_at ? `· ${cat.published_at.slice(0, 10)}` : ''}
                            </span>
                          </div>
                          <span className={`text-[10px] px-1.5 py-0.5 rounded font-mono ${cat.severity === 'RED' ? 'bg-rose-950 text-rose-300' : cat.severity === 'AMBER' ? 'bg-amber-950 text-amber-300' : 'bg-emerald-950 text-emerald-300'}`}>
                            {cat.severity}
                          </span>
                        </div>
                      ))}
                    </div>
                  </div>
                )}

                {/* Full Multi-Agent AI Research Summary (Stock Detail View) */}
                <AiResearchCard
                  symbol={signal.symbol}
                  market={signal.market}
                  variant="full"
                />

                {/* Unverified Catalysts / Rumors if present */}
                {dossier.evidence && dossier.evidence.unverified_catalysts && dossier.evidence.unverified_catalysts.length > 0 && (
                  <div className="bg-amber-950/20 p-3 rounded-lg border border-amber-800/40 text-xs space-y-2">
                    <span className="text-[11px] font-semibold text-amber-400 uppercase tracking-wider block">
                      Unverified Reports & Rumors ({dossier.evidence.unverified_catalysts.length}) — Excluded from Verified Evidence
                    </span>
                    <div className="space-y-1">
                      {dossier.evidence.unverified_catalysts.map((cat) => (
                        <div key={cat.id} className="text-xs text-slate-400 bg-slate-900/60 p-1.5 rounded">
                          <span className="italic">"{cat.title}"</span> — {cat.source} (Unconfirmed)
                        </div>
                      ))}
                    </div>
                  </div>
                )}
              </div>
            ) : null}
          </div>
        </div>
      )}
    </div>
  );
};
