/** F&O records are experimental paper observations, never broker orders. */
export interface FnoContract {
  instrument_key?: string;
  expiry?: string;
  strike?: number | null;
  option_type?: 'CE' | 'PE';
  lot_size?: number | null;
  tick_size?: number | null;
  bid?: number | null;
  ask?: number | null;
  bid_size?: number | null;
  ask_size?: number | null;
  last_price?: number | null;
  quote_timestamp?: string | null;
  volume?: number | null;
  oi?: number | null;
}

export interface FnoCandidate {
  strategy_id: string;
  strategy_name?: string;
  status: string;
  direction?: string | null;
  reason?: string | null;
  contract?: FnoContract | null;
  quantity?: number | null;
  estimated_entry?: number | null; // per option unit, with simulated slippage
  estimated_cost?: number | null;   // estimated round-trip fees, excluding premium
  total_risk?: number | null;       // premium + estimated fees
  signal_key?: string | null;
  signal_timestamp?: string | null;
}

export interface FnoPosition {
  signal_key?: string;
  contract: FnoContract;
  quantity: number;
  entry_price: number;
  entry_fees?: number | null;
  entry_cost?: number | null;
  total_risk?: number | null;
  entered_at?: string | null;
  planned_exit_at?: string | null;
  status?: string;
  last_mark_price?: number | null;
  last_mark_at?: string | null;
}

export interface FnoAccount {
  strategy_id: string;
  strategy_name?: string;
  enabled?: boolean;
  initial_capital?: number | null;
  cash?: number | null;
  equity?: number | null;
  worst_case_equity?: number | null;
  realized_pnl?: number | null;
  open_position?: FnoPosition | null;
  pending_signal?: FnoCandidate | null;
  last_status?: string | null;
  last_reason?: string | null;
}

export interface FnoEvent {
  event_id?: string;
  event_type: string;
  strategy_id: string;
  session_date?: string | null;
  observed_at?: string | null;
  contract?: FnoContract | null;
  quantity?: number | null;
  price?: number | null;
  fees?: number | null;
  total_risk?: number | null;
  reason?: string | null;
  net_pnl?: number | null;
}

export interface FnoSettings {
  enabled?: boolean;
  telegram_enabled?: boolean;
  paper_only?: boolean;
  virtual_capital_per_strategy?: number | null;
  max_premium_risk?: number | null;
  entry_cutoff_ist?: string | null;
  close_cutoff_ist?: string | null;
}

/** Optional corroboration of the NIFTY observation; never an option fill source. */
export interface FnoSecondaryObservation {
  source?: 'angelone' | null;
  status?: 'DISABLED' | 'NOT_APPLICABLE' | 'PENDING' | 'UNAVAILABLE' | 'IDENTITY_MISMATCH' | 'STALE_DATA' | 'NOT_SIMULTANEOUS' | 'VERIFIED' | 'DIVERGENT_QUOTES' | null;
  reason?: string | null;
  as_of?: string | null;
  identity_matches?: number | null;
  fresh_quotes?: number | null;
  compared_quotes?: number | null;
  max_mid_difference_pct?: number | null;
  historical_observation?: boolean;
}

export interface FnoStatus {
  status: string;
  reason?: string | null;
  last_run_status?: string | null;
  last_run_reason?: string | null;
  source?: string | null;
  candles_source?: 'upstox' | 'angelone' | null;
  secondary?: FnoSecondaryObservation | null;
  underlying?: string | null;
  spot?: number | null;
  as_of?: string | null;
  server_time?: string | null;
  snapshot_age_seconds?: number | null;
  snapshot_is_historical?: boolean;
  initialized?: boolean;
  market_open?: boolean | null;
  calendar_open?: boolean;
  calendar_verified?: boolean;
  provider_market_open?: boolean | null;
  market_state?: string | null;
  session_date?: string | null;
  market_timezone?: string;
  enabled?: boolean;
  provider_configured?: boolean;
  telegram_enabled?: boolean;
  telegram_configured?: boolean;
  alerts_enabled?: boolean;
  run_allowed?: boolean;
  paper_only?: boolean;
  experimental?: boolean;
  mode?: string;
  candidates?: FnoCandidate[];
  accounts?: FnoAccount[];
  strategy_accounts?: FnoAccount[];
  events?: FnoEvent[];
  recent_events?: FnoEvent[];
  settings?: FnoSettings;
}
