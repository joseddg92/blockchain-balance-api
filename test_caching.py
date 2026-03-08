import pytest
import asyncio
from fastapi.testclient import TestClient
from app import app
from utils import _balance_cache, MAX_BALANCE_CACHE_SIZE
from unittest.mock import patch, AsyncMock

client = TestClient(app)

@pytest.fixture(autouse=True)
def clear_cache():
    _balance_cache.clear()

def test_btc_cache():
    address = "1A1zP1eP5QGefi2DMPTfTL5SLmv7DivfNa"

    with patch("btc.update_balance", new_callable=AsyncMock) as mock_update:
        mock_update.return_value = 1.23

        # First request should call fetch (via update_balance)
        response = client.get(f"/btc/{address}")
        assert response.status_code == 200
        assert response.json() == 1.23
        assert mock_update.call_count == 1

        # Second request should use cache
        response = client.get(f"/btc/{address}")
        assert response.status_code == 200
        assert response.json() == 1.23
        assert mock_update.call_count == 1

def test_btc_full_bypass_cache():
    address = "1A1zP1eP5QGefi2DMPTfTL5SLmv7DivfNa"

    # Need to patch where it's USED, which is btc.py
    with patch("btc.fetch_btc_balance", new_callable=AsyncMock) as mock_fetch:
        mock_fetch.return_value = {
            "address": address,
            "balance_satoshi": 100000000,
            "balance_btc": 1.0,
            "confirmed_balance_satoshi": 100000000,
            "unconfirmed_balance_satoshi": 0
        }

        # First request with full=true
        response = client.get(f"/btc/{address}?full=true")
        assert response.status_code == 200
        assert response.json()["balance_btc"] == 1.0

        # Second request with full=true should NOT use cache
        response = client.get(f"/btc/{address}?full=true")
        assert response.status_code == 200
        assert mock_fetch.call_count == 2

def test_lru_eviction():
    # Set a smaller cache size for testing if possible, or just use the real one
    # Fill cache
    with patch("btc.update_balance", new_callable=AsyncMock) as mock_update:
        mock_update.return_value = 0.0

        # We'll use a smaller number and mock the size if possible,
        # but since it's a constant in utils, let's just test it works with a few items
        # and then assume the 1024 limit works if we trust the implementation.
        # Actually, let's just run a loop for 1034 items, it should be fast with mocks.

        for i in range(MAX_BALANCE_CACHE_SIZE + 10):
            client.get(f"/btc/addr_{i}")

        assert len(_balance_cache) == MAX_BALANCE_CACHE_SIZE

        # The first few should be evicted
        # Cache keys are hashes, so we need to check values or re-generate keys
        # But we can just check the number of items first.
