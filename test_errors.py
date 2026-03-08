import pytest
from fastapi.testclient import TestClient
from app import app
from unittest.mock import patch, AsyncMock

client = TestClient(app)

def test_btc_404():
    address = "invalid_address"

    with patch("btc.update_balance", new_callable=AsyncMock) as mock_update, \
         patch("btc.fetch_btc_balance", new_callable=AsyncMock) as mock_fetch:

        mock_update.side_effect = Exception("Bitcoin address not found")
        mock_fetch.side_effect = Exception("Bitcoin address not found")

        # Test full=false (simple)
        response = client.get(f"/btc/{address}")
        assert response.status_code == 404
        assert response.json()["detail"] == "Bitcoin address not found"

        # Test full=true
        response = client.get(f"/btc/{address}?full=true")
        assert response.status_code == 404
