export interface SignalDeliveryStatus {
  paper_alerts: boolean;
  swing_effective: boolean;
  fno_effective: boolean;
  swing_monitoring_enabled: boolean;
  fno_monitoring_enabled: boolean;
  live_signals: false;
  live_locked: true;
  live_reason: string;
}

import { BacktestMetrics, JournalEntry, OpportunityDossier, Position, Signal, TradePlan } from '../types';
import type { FnoStatus } from '../types/fno';
import { hostedOwnerSession, hostedAccessToken, currentHostedGrant, clearHostedGrant, ownerSessionIdentity } from './ownerBrowserSession';

export const isLoopbackHost = (hostname: string) => ['localhost', '127.0.0.1', '[::1]', '::1'].includes(hostname.toLowerCase());

export function resolveApiBase(configured: string | undefined, production: boolean, hostname: string): string {
  // A production build served by the local FastAPI SPA must use its own API,
  // not a remote URL baked into the hosted build. Vite/Vercel proxy /api when
  // no explicit base is configured.
  const base = configured?.trim().replace(/\/+$/, '') || '';
  const standardLocalBackend = /^https?:\/\/(localhost|127\.0\.0\.1|\[::1\]):8000(?:\/api)?$/i.test(base);
  if (isLoopbackHost(hostname) && (production || standardLocalBackend)) return '/api';
  return base.endsWith('/api') ? base : `${base}/api`;
}

export const API_BASE = resolveApiBase(import.meta.env.VITE_API_BASE_URL, import.meta.env.PROD, window.location.hostname);

export async function apiFetch(url: string, init?: RequestInit): Promise<Response> {
  const identity = ownerSessionIdentity();
  const token = hostedOwnerSession ? await hostedAccessToken() : sessionStorage.getItem('algo_trading_api_token');
  if (hostedOwnerSession && !token) {
    if (identity === ownerSessionIdentity()) {
      clearHostedGrant();
      window.dispatchEvent(new Event('algo_auth_required'));
    }
    throw new Error('Private workspace session expired.');
  }
  const headers = new Headers(init?.headers);
  if (token) headers.set('Authorization', `Bearer ${token}`);
  // Remember-device cookie is used only by the first-party /api/auth route.
  // Existing direct Render REST/SSE continue with a short-lived access grant.
  const res = await fetch(url, { ...init, headers, ...(hostedOwnerSession ? {credentials:'omit' as RequestCredentials,cache:'no-store' as RequestCache} : {}) });
  // A delayed 401 from an earlier session must not lock a newly unlocked one.
  if (res.status === 401 && identity === ownerSessionIdentity() &&
      token === (hostedOwnerSession ? currentHostedGrant() : sessionStorage.getItem('algo_trading_api_token'))) {
    if (hostedOwnerSession) {
      // Some broker/provider endpoints themselves return 401. Verify the
      // remembered owner session before locking the whole workspace; never
      // replay potentially mutating requests automatically.
      try {
        if (!await hostedAccessToken(true) && identity === ownerSessionIdentity()) {
          clearHostedGrant();
          window.dispatchEvent(new Event('algo_auth_required'));
        }
      } catch { /* Network/DB uncertainty is not proof of revoked auth. */ }
    } else {
      sessionStorage.removeItem('algo_trading_api_token');
      window.dispatchEvent(new Event('algo_auth_required'));
    }
  }
  return res;
}

export async function fetchJson<T = any>(url: string, init?: RequestInit): Promise<T> {
  const res = await apiFetch(url, init);
  if (!res.ok) {
    const text = await res.text();
    let detail = '';
    try {
      const parsed = JSON.parse(text);
      const rawDetail = parsed.detail || parsed.message || `Server returned ${res.status}`;
      detail = typeof rawDetail === 'string' ? rawDetail : JSON.stringify(rawDetail);
    } catch {
      if (text.includes('<!DOCTYPE') || text.includes('<html') || text.includes('The page could not be found')) {
        detail = `Backend API unreachable (${res.status} Not Found at ${url}). If hosted on Vercel, please set VITE_API_BASE_URL to your active FastAPI backend server.`;
      } else {
        detail = `Server returned ${res.status}: ${text.slice(0, 120)}`;
      }
    }
    throw new Error(detail);
  }
  const contentType = res.headers.get('content-type') || '';
  if (!contentType.includes('application/json')) {
    const text = await res.text();
    if (text.includes('<!DOCTYPE') || text.includes('<html')) {
      throw new Error(`API returned HTML instead of JSON. Ensure VITE_API_BASE_URL points to the FastAPI backend.`);
    }
    try {
      return JSON.parse(text);
    } catch {
      throw new Error(`Invalid JSON received: ${text.slice(0, 100)}`);
    }
  }
  return res.json();
}

export interface CandleBar {
  time: string | number;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
  ema20?: number | null;
  ema50?: number | null;
  sma50?: number | null;
  sma150?: number | null;
  sma200?: number | null;
  rsi14?: number | null;
  atr14?: number | null;
}

export interface TrendTemplateRule {
  rule: string;
  passed: boolean;
  actual: string;
  expected: string;
}

export interface StrategyOverlay {
  signal_id?: number;
  setup: string;
  trigger: number | null;
  entry_zone_high: number | null;
  stop: number | null;
  target1: number | null;
  target2?: number | null;
  state: string;
  levels_valid?: boolean;
  setup_session?: string | null;
  valid_until?: string | null;
  rs_rank?: number | null;
  atr?: number | null;
  reasons: string[];
  vcp_base?: {
    base_bars: number;
    start_time: string | number;
    end_time: string | number;
    base_high: number;
    base_low: number;
    pivot: number;
  } | null;
  trend_template?: TrendTemplateRule[];
}

export interface BarsHistory {
  source?: string | null;
  price_basis?: string | null;
  first_time?: string | number | null;
  last_time?: string | number | null;
  oldest?: string | number | null;
  latest?: string | number | null;
  has_more?: boolean | null;
  next_before?: string | null;
  status?: string | null;
  note?: string | null;
}

export interface BarsResponse {
  symbol: string;
  market: string;
  timeframe: string;
  provider: string;
  feed_status: 'LIVE' | 'DELAYED' | 'STALE' | 'DISCONNECTED';
  market_open?: boolean;
  last_quote_time?: string | null;
  current_price?: number | null;
  bars: CandleBar[];
  strategy_overlay?: StrategyOverlay | null;
  history?: BarsHistory | null;
}

export const apiClient = {
  async getFnoStatus(signal?: AbortSignal): Promise<FnoStatus> {
    return fetchJson<FnoStatus>(`${API_BASE}/fno/status`, { signal });
  },

  async setFnoStrategy(id: string, enabled: boolean) {
    return fetchJson(`${API_BASE}/fno/strategies/${encodeURIComponent(id)}`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ enabled }) });
  },
  async runFnoPaper(): Promise<FnoStatus> {
    return fetchJson<FnoStatus>(`${API_BASE}/fno/run`, { method: 'POST' });
  },
  async getHealth() {
    return fetchJson(`${API_BASE}/health`);
  },

  async getRegime(market: string = 'IN') {
    return fetchJson(`${API_BASE}/regime?market=${market}`);
  },

  async getTradePlan(market: string = 'IN', date?: string): Promise<TradePlan> {
    const url = date ? `${API_BASE}/plan?market=${market}&date=${date}` : `${API_BASE}/plan?market=${market}`;
    return fetchJson<TradePlan>(url);
  },

  async runScan(market: string = 'IN'): Promise<any> {
    return fetchJson<any>(`${API_BASE}/scan/run?market=${market}`, { method: 'POST' });
  },

  async getScanStatus(market: string = 'IN'): Promise<{ status: string; market: string; error?: string | null }> {
    return fetchJson(`${API_BASE}/scan/status?market=${market}`);
  },

  async getSignalDetail(id: number): Promise<Signal> {
    return fetchJson<Signal>(`${API_BASE}/signals/${id}`);
  },

  async getOpportunityDossier(symbol: string, market: string = 'IN'): Promise<OpportunityDossier> {
    return fetchJson<OpportunityDossier>(`${API_BASE}/opportunities/${encodeURIComponent(symbol)}/dossier?market=${market}`);
  },

  async getWatchlist(market: string = 'IN') {
    return fetchJson(`${API_BASE}/watchlist?market=${market}`);
  },

  async getWatchlists(market: string = 'IN') {
    return fetchJson(`${API_BASE}/watchlists?market=${market}`);
  },

  async createWatchlist(name: string, market: string = 'IN') {
    return fetchJson(`${API_BASE}/watchlists`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name, market }),
    });
  },

  async deleteWatchlist(id: number) {
    return fetchJson(`${API_BASE}/watchlists/${id}`, { method: 'DELETE' });
  },

  async getWatchlistItems(watchlistId: number, includeQuotes = true) {
    return fetchJson(`${API_BASE}/watchlists/${watchlistId}/items${includeQuotes ? "" : "?include_quotes=false"}`);
  },

  async addWatchlistItem(watchlistId: number, data: { symbol: string; notes?: string; source?: string }) {
    return fetchJson(`${API_BASE}/watchlists/${watchlistId}/items`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(data),
    });
  },

  async removeWatchlistItem(watchlistId: number, itemId: number) {
    return fetchJson(`${API_BASE}/watchlists/${watchlistId}/items/${itemId}`, { method: 'DELETE' });
  },

  async importWatchlistSymbols(watchlistId: number, rawText: string, sourceTag: string = 'MANUAL_IMPORT') {
    return fetchJson(`${API_BASE}/watchlists/${watchlistId}/import`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ raw_text: rawText, source_tag: sourceTag }),
    });
  },

  async getQuotes(symbols: string[], market: string = 'IN', signal?: AbortSignal): Promise<Record<string, any>> {
    return fetchJson<Record<string, any>>(`${API_BASE}/quotes?symbols=${encodeURIComponent(symbols.join(','))}&market=${market}`, { signal });
  },

  async getBars(symbol: string, market: string = 'IN', tfOrN: string | number = '1d', n: number = 600,
    options?: { before?: string; historySource?: string; signal?: AbortSignal }): Promise<BarsResponse> {
    const tf = typeof tfOrN === 'string' ? tfOrN : '1d';
    const limit = typeof tfOrN === 'number' ? tfOrN : n;
    const query = new URLSearchParams({ market, tf, n: String(limit) });
    if (options?.before) query.set('before', options.before);
    if (options?.historySource) query.set('history_source', options.historySource);
    return fetchJson<BarsResponse>(`${API_BASE}/bars/${encodeURIComponent(symbol)}?${query}`, { signal: options?.signal });
  },

  async getPositions(status: string = 'OPEN', market?: string, includeQuotes = true): Promise<Position[]> {
    const url = market ? `${API_BASE}/positions?status=${status}&market=${market}` : `${API_BASE}/positions?status=${status}`;
    return fetchJson<Position[]>(url + (includeQuotes ? '' : '&include_quotes=false'));
  },

  async createPosition(data: {
    symbol: string;
    market: string;
    entry_price: number;
    qty: number;
    initial_stop: number;
    target1: number;
    signal_id?: number;
    mode?: string;
    notes?: string;
  }) {
    return fetchJson(`${API_BASE}/positions`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(data),
    });
  },

  async updatePosition(id: number, data: { active_stop?: number; target1?: number; notes?: string }) {
    return fetchJson(`${API_BASE}/positions/${id}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(data),
    });
  },

  async closePosition(id: number, data: { exit_price: number; exit_reason: string; qty?: number; note?: string }) {
    return fetchJson(`${API_BASE}/positions/${id}/close`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(data),
    });
  },

  async getJournal(): Promise<JournalEntry[]> {
    return fetchJson<JournalEntry[]>(`${API_BASE}/journal`);
  },

  async getStats() {
    return fetchJson(`${API_BASE}/stats`);
  },

  async getPortfolioValuation(includeQuotes = true) {
    return fetchJson(`${API_BASE}/portfolio/valuation${includeQuotes ? "" : "?include_quotes=false"}`);
  },

  async getPortfolioStatus() {
    return fetchJson(`${API_BASE}/portfolio/status`);
  },

  async syncPortfolio() {
    return fetchJson(`${API_BASE}/portfolio/sync`, { method: 'POST' });
  },

  async getKiteLoginUrl() {
    return fetchJson(`${API_BASE}/portfolio/kite/login-url`);
  },

  async runBacktest(params: {
    market: string;
    start_date?: string;
    end_date?: string;
    capital?: number;
    setup_filter?: string;
  }) {
    return fetchJson(`${API_BASE}/backtests`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(params),
    });
  },

  async getNews(symbol?: string, days: number = 14, market?: string) {
    try {
      const params = new URLSearchParams();
      if (symbol) params.append('symbol', symbol);
      if (days) params.append('days', days.toString());
      if (market) params.append('market', market);
      const res = await apiFetch(`${API_BASE}/news?${params.toString()}`);
      if (!res.ok) return [];
      const data = await res.json();
      return Array.isArray(data) ? data : [];
    } catch {
      return [];
    }
  },

  async refreshNews(market: string = 'IN') {
    try {
      const res = await apiFetch(`${API_BASE}/news/refresh?market=${market}`, {
        method: 'POST',
      });
      if (!res.ok) throw new Error(`News refresh failed (${res.status})`);
      return await res.json();
    } catch (e) {
      console.error('Error refreshing news:', e);
      return { status: 'ERROR', message: String(e) };
    }
  },

  async getNewsSourcesHealth() {
    try {
      const res = await apiFetch(`${API_BASE}/news/sources/health`);
      if (!res.ok) return [];
      const data = await res.json();
      return Array.isArray(data) ? data : [];
    } catch {
      return [];
    }
  },

  async getMacroCalendar() {
    try {
      const res = await apiFetch(`${API_BASE}/news/macro`);
      if (!res.ok) return null;
      return await res.json();
    } catch {
      return null;
    }
  },

  async getCoverageGaps() {
    try {
      const res = await apiFetch(`${API_BASE}/news/coverage-gaps`);
      if (!res.ok) return [];
      const data = await res.json();
      return Array.isArray(data) ? data : [];
    } catch {
      return [];
    }
  },

  async getSignalDelivery() {
    return fetchJson<SignalDeliveryStatus>(`${API_BASE}/settings/signal-delivery`);
  },

  async setPaperAlerts(enabled: boolean) {
    return fetchJson<SignalDeliveryStatus>(`${API_BASE}/settings/signal-delivery`, {
      method: 'PUT', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ paper_alerts: enabled }),
    });
  },

  async getSettings() {
    return fetchJson(`${API_BASE}/settings`);
  },

  async updateSettings(data: any) {
    return fetchJson(`${API_BASE}/settings`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(data),
    });
  },

  async getAlerts() {
    return fetchJson(`${API_BASE}/alerts`);
  },

  async ackAlert(id: number) {
    return fetchJson(`${API_BASE}/alerts/${id}/ack`, { method: 'POST' });
  },

  async runScenarioLab(params: {
    symbol: string;
    market?: string;
    trigger: number;
    stop: number;
    asof_date?: string;
    n_simulations?: number;
    seed?: number;
  }) {
    return fetchJson(`${API_BASE}/scenario-lab`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(params),
    });
  },

  async getEarningsAnalysis(symbol: string, market: string = 'IN') {
    return fetchJson(`${API_BASE}/earnings/analysis?symbol=${symbol}&market=${market}`);
  },

  async getDecisionAudits(symbol?: string, market: string = 'IN') {
    const url = symbol ? `${API_BASE}/decision-audits?symbol=${symbol}&market=${market}` : `${API_BASE}/decision-audits?market=${market}`;
    return fetchJson(url);
  },

  async getFundamentalLights(symbol: string, market: string = 'IN') {
    return fetchJson(`${API_BASE}/fundamental-lights/${encodeURIComponent(symbol)}?market=${market}`);
  },

  async getLeadTime(market: string = 'IN') {
    return fetchJson(`${API_BASE}/research/lead-time?market=${market}&sessions=60`);
  },

  async getFundamentalOutcomes(market: string = 'IN') {
    return fetchJson(`${API_BASE}/research/fundamental-outcomes?market=${market}`);
  },

  async getPivotImpact(market: string = 'IN') {
    return fetchJson(`${API_BASE}/research/pivot-impact?market=${market}&sessions=60`);
  },

  async getValueRadar(market: string = 'IN') {
    return fetchJson(`${API_BASE}/value-radar?market=${market}`);
  },

  async getUniverseCoverage(market: string = 'IN', options: { limit?: number; offset?: number; status?: string } = {}) {
    const query = new URLSearchParams({ market, limit: String(options.limit ?? 100), offset: String(options.offset ?? 0) });
    if (options.status && options.status !== 'ALL') query.set('status', options.status);
    return fetchJson(`${API_BASE}/universe/coverage?${query.toString()}`);
  },

  async exportUniverseCoverageCsv(market: string = 'IN') {
    const res = await apiFetch(`${API_BASE}/universe/coverage/export-csv?market=${market}`);
    if (!res.ok) throw new Error(`CSV export failed (${res.status})`);
    return res.blob();
  },

  async auditSplitAdjustments(sampleSymbols?: string) {
    const q = sampleSymbols ? `?sample_symbols=${encodeURIComponent(sampleSymbols)}` : '';
    return fetchJson(`${API_BASE}/universe/audit-splits${q}`);
  },

  async importFundamentalsCsv(file: File) {
    const form = new FormData();
    form.append('file', file);
    return fetchJson(`${API_BASE}/fundamentals/import-csv`, { method: 'POST', body: form });
  },

  async getNeonServices() {
    try {
      return await fetchJson(`${API_BASE}/neon/services`);
    } catch {
      return null;
    }
  },

  async getTelegramStatus() {
    return fetchJson(`${API_BASE}/telegram/status`);
  },

  async testTelegram() {
    return fetchJson(`${API_BASE}/telegram/test`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
    });
  },

  async getMarketPulse(market: string = 'IN') {
    return fetchJson(`${API_BASE}/market/pulse?market=${market}`);
  },

  async searchSymbols(query: string, market: string = 'IN', includeQuotes = true) {
    return fetchJson(`${API_BASE}/search?q=${encodeURIComponent(query)}&market=${market}${includeQuotes ? '' : '&include_quotes=false'}`);
  },

  async getCustomAlerts(market?: string, activeOnly?: boolean) {
    let url = `${API_BASE}/alerts/custom`;
    const params = new URLSearchParams();
    if (market) params.append('market', market);
    if (activeOnly) params.append('active_only', 'true');
    const qs = params.toString();
    if (qs) url += `?${qs}`;
    return fetchJson(url);
  },

  async createCustomAlert(data: {
    symbol: string;
    market: string;
    target_price: number;
    condition: string;
    notes?: string;
  }) {
    return fetchJson(`${API_BASE}/alerts/custom`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(data),
    });
  },

  async deleteCustomAlert(id: number) {
    return fetchJson(`${API_BASE}/alerts/custom/${id}`, {
      method: 'DELETE',
    });
  },

  async getDataCoverage(market: string = 'IN') {
    return fetchJson(`${API_BASE}/data/coverage?market=${market}`);
  },

  async triggerHistoricalIngestion(data: { market: string; target_sessions?: number }) {
    return fetchJson(`${API_BASE}/data/ingest`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(data),
    });
  },

  async getIngestionStatus(runId?: string) {
    const qs = runId ? `?run_id=${encodeURIComponent(runId)}` : '';
    return fetchJson(`${API_BASE}/data/ingest/status${qs}`);
  },

  // Paper Trading & Research Extension (Cycle 4)
  // NOTE: replay/run POST endpoint removed — Phase 4 validation freeze in effect.
  async getPaperTradingOverview() {
    return fetchJson(`${API_BASE}/paper-trading/overview`);
  },

  async getPaperTradingStrategy(strategyId: string) {
    return fetchJson(`${API_BASE}/paper-trading/strategy/${encodeURIComponent(strategyId)}`);
  },

  async getPaperTradingReplay(stress: boolean = false) {
    return fetchJson(`${API_BASE}/paper-trading/replay?stress=${stress ? 'true' : 'false'}`);
  },

  async getPaperTradingAiNotes(symbol?: string) {
    const qs = symbol ? `?symbol=${encodeURIComponent(symbol)}` : '';
    return fetchJson(`${API_BASE}/paper-trading/ai-notes${qs}`);
  },

  // Prospective Paper Trading (Cycle 4 Live Telemetry)
  async getProspectivePaperOverview() {
    return fetchJson(`${API_BASE}/paper-trading/prospective/overview`);
  },

  async getProspectivePaperStrategy(strategyId: string) {
    return fetchJson(`${API_BASE}/paper-trading/prospective/strategy/${encodeURIComponent(strategyId)}`);
  },

  // AI Research Agents (informational only — feature flags default OFF)
  async getAiStatus() {
    return fetchJson(`${API_BASE}/ai/status`);
  },

  async getAiNewsAnalysis(eventId: number) {
    return fetchJson(`${API_BASE}/ai/news/${eventId}`);
  },

  async analyzeAiNews(eventId: number) {
    return fetchJson(`${API_BASE}/ai/news/${eventId}/analyze`, { method: 'POST' });
  },

  async getAiResearch(symbol: string, market: string = "IN") {
    return fetchJson(`${API_BASE}/ai/research/${encodeURIComponent(symbol)}?market=${encodeURIComponent(market)}`);
  },

  async getAiResearchFull(symbol: string, market: string = "IN") {
    return fetchJson(`${API_BASE}/ai/research/${encodeURIComponent(symbol)}/full?market=${encodeURIComponent(market)}`);
  },

  async analyzeAiResearch(symbol: string, market: string = 'IN', newsEventId?: number) {
    const params = new URLSearchParams({ market });
    if (newsEventId) params.set('news_event_id', String(newsEventId));
    return fetchJson(`${API_BASE}/ai/research/${encodeURIComponent(symbol)}/analyze?${params.toString()}`, {
      method: 'POST',
    });
  },

  async getAiResearchHistory(symbol: string, limit: number = 10, market: string = "IN") {
    return fetchJson(`${API_BASE}/ai/research/${encodeURIComponent(symbol)}/history?limit=${limit}&market=${encodeURIComponent(market)}`);
  },
};
