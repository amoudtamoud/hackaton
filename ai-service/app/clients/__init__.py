from app.clients.backend_client import BackendClient, HttpBackendClient
from app.clients.mock_data_quality_client import MockDataQualityClient
from app.core.config import Settings


def create_backend_client(settings: Settings) -> BackendClient:
    return MockDataQualityClient() if settings.mock_backend else HttpBackendClient(settings)
