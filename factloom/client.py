"""Network calls only happen when the caller uses Exchange methods."""
import httpx
from .core import Fact


class Exchange:
    def __init__(self, url, token=""):
        self.url = url.rstrip("/")
        self.token = token

    def _api(self, path, body=None):
        headers = {"Authorization": f"Bearer {self.token}"} if self.token else {}
        res = httpx.request("POST" if body is not None else "GET",
                            self.url + "/v1/" + path, headers=headers, json=body, timeout=30)
        res.raise_for_status()
        return res.json()

    def register(self):
        self.token = self._api("register", {})["token"]
        return self.token

    def account(self):
        return self._api("account")

    def submit(self, facts, *, rights_confirmed: bool):
        return self._api("submit", {"facts": [f.model_dump() for f in facts],
                                    "rights_confirmed": rights_confirmed})

    def download(self, limit=10, *, history=False, offset=0):
        data = self._api("download", dict(limit=limit, history=history, offset=offset))
        return [Fact.model_validate(row) for row in data["facts"]]

    def checkout(self):
        return self._api("checkout", {})["url"]
