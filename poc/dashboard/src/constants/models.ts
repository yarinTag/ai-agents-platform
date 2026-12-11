export type ModelTier = 'executive' | 'architect' | 'developer' | 'worker' | 'default';

export interface ModelOption {
  label: string;
  value: string;
  name?: string;
  provider: 'Anthropic Claude' | 'NVIDIA NIM' | 'System Default' | string;
  tier: ModelTier;
  contextWindow: number;
  badgeColor: string;
  description: string;
  isDefault?: boolean;
}

export interface ModelGroup {
  label: string;
  options: ModelOption[];
}

export const AI_MODELS: ModelOption[] = [
  // System Default
  {
    label: 'Platform API Default',
    value: 'default',
    name: 'Platform API Default',
    provider: 'System Default',
    tier: 'default',
    contextWindow: 200000,
    badgeColor: '#0ea5e9',
    description: 'Default model of the configured API provider',
    isDefault: true,
  },
  // Anthropic Claude Family
  {
    label: 'Claude Sonnet 5.5 (Coding)',
    value: 'claude-sonnet-5-5',
    name: 'Claude Sonnet 5.5',
    provider: 'Anthropic Claude',
    tier: 'developer',
    contextWindow: 1000000,
    badgeColor: '#3b82f6',
    description: 'General-purpose coding and tool use with adaptive thinking',
  },
  {
    label: 'Claude Haiku 5.5 (Fast Worker)',
    value: 'claude-haiku-5-5',
    name: 'Claude Haiku 5.5',
    provider: 'Anthropic Claude',
    tier: 'worker',
    contextWindow: 1000000,
    badgeColor: '#10b981',
    description: 'Low-latency model for high-volume tasks',
  },
  {
    label: 'Claude Opus 5.5 (Architect)',
    value: 'claude-opus-5-5',
    name: 'Claude Opus 5.5',
    provider: 'Anthropic Claude',
    tier: 'architect',
    contextWindow: 1000000,
    badgeColor: '#a855f7',
    description: 'Model for long-running coding and high-level architectural planning',
  },
  // NVIDIA NIM Family
  {
    label: 'Nemotron 3 Super 120B (Executive)',
    value: 'nvidia_nim/nvidia/nemotron-3-super-120b-a12b',
    name: 'Nemotron 3 Super 120B',
    provider: 'NVIDIA NIM',
    tier: 'executive',
    contextWindow: 128000,
    badgeColor: '#6366f1',
    description: 'Enterprise grade open-weights model hosted on NVIDIA NIM infrastructure',
  },
  {
    label: 'Llama 3.3 70B Instruct (Fast Worker)',
    value: 'nvidia_nim/meta/llama-3.3-70b-instruct',
    name: 'Llama 3.3 70B Instruct',
    provider: 'NVIDIA NIM',
    tier: 'worker',
    contextWindow: 128000,
    badgeColor: '#f97316',
    description: 'High-performance general instruction tuned model via NIM gateway',
  },
];

export const MODEL_GROUPS: ModelGroup[] = [
  {
    label: 'System Default',
    options: AI_MODELS.filter((m) => m.provider === 'System Default'),
  },
  {
    label: 'Anthropic Claude',
    options: AI_MODELS.filter((m) => m.provider === 'Anthropic Claude'),
  },
  {
    label: 'NVIDIA NIM',
    options: AI_MODELS.filter((m) => m.provider === 'NVIDIA NIM'),
  },
];

export const formatContextWindow = (tokens: number): string => {
  if (tokens >= 1000000) {
    return `${(tokens / 1000000).toFixed(0)}M`;
  }
  if (tokens >= 1000) {
    return `${(tokens / 1000).toFixed(0)}K`;
  }
  return `${tokens}`;
};

export const getModelTierLabel = (tier?: string): string => {
  switch (tier?.toLowerCase()) {
    case 'executive':
      return 'Executive';
    case 'architect':
      return 'Architect';
    case 'developer':
    case 'coding':
      return 'Coding';
    case 'worker':
      return 'Fast Worker';
    case 'default':
      return 'Default';
    default:
      return tier || 'General';
  }
};

export const getModelTierColor = (tier?: string): string => {
  switch (tier?.toLowerCase()) {
    case 'executive':
      return '#eab308'; // gold / amber
    case 'architect':
      return '#a855f7'; // purple
    case 'developer':
    case 'coding':
      return '#3b82f6'; // blue
    case 'worker':
      return '#10b981'; // emerald green
    case 'default':
      return '#0ea5e9'; // cyan
    default:
      return '#8b949e';
  }
};
