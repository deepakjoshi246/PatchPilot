from patchpilot_api.config import Settings
from patchpilot_api.providers.interface import ProviderInterface
from patchpilot_api.providers.mock import DeterministicMockProvider
from patchpilot_api.providers.nebius import NebiusProvider


def create_provider(settings: Settings) -> ProviderInterface:
    if settings.provider_mode == "mock":
        return DeterministicMockProvider()
    if not settings.nebius_api_key.get_secret_value():
        raise ValueError("NEBIUS_API_KEY is required when the Nebius provider is enabled.")
    return NebiusProvider(settings)
