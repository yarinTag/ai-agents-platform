"""Enterprise direct model provider adapters (AWS Bedrock & Azure OpenAI)."""
from .azure_openai_adapter import (
    AZURE_OPENAI_MODELS,
    AZURE_OPENAI_PRICING,
    AzureOpenAIAdapter,
    AzureOpenAIError,
    AzureOpenAIOutcomeUnknownError,
    AzureOpenAIUsageError,
)
from .bedrock_adapter import (
    ALLOWED_BEDROCK_REGIONS,
    BEDROCK_MODELS,
    BEDROCK_PRICING,
    BedrockAdapter,
    BedrockAdapterError,
    BedrockBudgetOutcomeUnknownError,
)

PROVIDER_PRICING_USD_PER_1M: dict[str, dict[str, dict[str, float]]] = {
    'direct_bedrock': dict(BEDROCK_PRICING),
    'direct_azure_openai': dict(AZURE_OPENAI_PRICING),
}

__all__ = [
    'ALLOWED_BEDROCK_REGIONS',
    'AZURE_OPENAI_MODELS',
    'AZURE_OPENAI_PRICING',
    'AzureOpenAIAdapter',
    'AzureOpenAIError',
    'AzureOpenAIOutcomeUnknownError',
    'AzureOpenAIUsageError',
    'BEDROCK_MODELS',
    'BEDROCK_PRICING',
    'BedrockAdapter',
    'BedrockAdapterError',
    'BedrockBudgetOutcomeUnknownError',
    'PROVIDER_PRICING_USD_PER_1M',
]
