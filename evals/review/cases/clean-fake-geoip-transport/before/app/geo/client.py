"""Country lookup for sign-up fraud checks, backed by an external GeoIP API."""

import json
import urllib.request


class GeoClient:
    def __init__(self, base_url, api_key):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key

    def lookup_country(self, ip):
        req = urllib.request.Request(
            f"{self.base_url}/v1/ip/{ip}",
            headers={"Authorization": f"Bearer {self.api_key}"},
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            data = json.load(resp)
        return data["country"]["iso_code"]
