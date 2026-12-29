import {
  Activity,
  BarChart2,
  BookOpen,
  Clock,
  Compass,
  FlaskConical,
  LayoutGrid,
  LineChart,
  LucideIcon,
  Newspaper,
  Settings,
  ShieldCheck,
} from 'lucide-react';

export interface NavItem {
  to: string;
  label: string;
  icon: LucideIcon;
  description?: string;
}

export interface NavGroup {
  group: string;
  items: NavItem[];
}

// Strategy configuration and paper results remain separate routes/views, not duplicate screens.
export const NAV_GROUPS: NavGroup[] = [
  {
    group: 'Market workspace',
    items: [
      { to: '/', label: 'Overview & scanner', icon: Compass, description: 'Stock opportunities and market overview' },
      { to: '/watchlist', label: 'Watchlist & quotes', icon: Clock },
      { to: '/heatmap', label: 'Market heatmap', icon: LayoutGrid },
      { to: '/news', label: 'News & disclosures', icon: Newspaper },
    ],
  },
  {
    group: 'Swing trading',
    items: [
      { to: '/strategy-lab', label: 'Swing strategies', icon: FlaskConical, description: 'Review Swing strategy definitions and paper evidence' },
      { to: '/paper-trading', label: 'Swing paper trading', icon: LineChart, description: 'Paper balances, fills and performance' },
    ],
  },
  {
    group: 'F&O trading',
    items: [
      { to: '/strategy-lab?market=fno', label: 'F&O strategies', icon: FlaskConical, description: 'Configure and test intraday F&O strategies' },
      { to: '/fno-signals', label: 'F&O paper signals', icon: LineChart, description: 'Live-data paper signals and simulated results' },
    ],
  },
  {
    group: 'Review & portfolio',
    items: [
      { to: '/journal', label: 'Trade journal', icon: BookOpen },
      { to: '/backtests', label: 'Backtest results', icon: Activity, description: 'Compare Swing historical evidence and F&O backtests' },
      { to: '/positions', label: 'Broker portfolio', icon: BarChart2 },
    ],
  },
  {
    group: 'Workspace settings',
    items: [
      { to: '/system', label: 'System health', icon: ShieldCheck },
      { to: '/settings', label: 'Settings', icon: Settings },
    ],
  },
];

export const ALL_NAV_ITEMS: NavItem[] = NAV_GROUPS.flatMap((g) => g.items);

export function matchesNavItem(item: NavItem, pathname: string, search = '') {
  const [path, query] = item.to.split('?');
  if (pathname !== path) return false;
  if (path === '/strategy-lab') return (new URLSearchParams(search).get('market') === 'fno') === Boolean(query);
  return true;
}

export function workspaceTabId(item: NavItem) {
  if (item.to === '/') return 'overview';
  return item.to === '/strategy-lab?market=fno' ? 'strategy-lab-fno' : item.to.slice(1);
}
