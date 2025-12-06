import os
from typing import Any, Dict, Optional

import requests
from dotenv import load_dotenv

load_dotenv()

API_BASE = "http://api.exchangerate.host"


def _build_access_key(access_key: Optional[str]) -> Optional[str]:
    return access_key or os.getenv("CURRENCY_ACCESS_KEY")


def convert_currency(amount: float, from_currency: str, to_currency: str, access_key: Optional[str] = None) -> Optional[Dict[str, Any]]:
    url = f"{API_BASE}/convert"
    params = {
        "access_key": _build_access_key(access_key),
        "from": from_currency,
        "to": to_currency,
        "amount": amount,
    }
    try:
        response = requests.get(url, params=params, timeout=15)
        response.raise_for_status()
        data = response.json()
        if data.get("success"):
            return data
        error = data.get("error", {})
        print(f"API Error: {error.get('info', 'Unknown error')}")
        return None
    except requests.exceptions.RequestException as exc:
        print(f"Request failed: {exc}")
        return None


def get_all_suppored_currencies(access_key: Optional[str] = None) -> Optional[Dict[str, Any]]:
    # API /symbols может быть недоступен в текущем плане; используем convert для проверки
    return None


if __name__ == "__main__":
    print(convert_currency(100, "USD", "ZWL"))